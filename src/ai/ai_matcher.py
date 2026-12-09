#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI智能匹配模块 - 用于自动选择最佳搜索结果"""

import asyncio
import json
import logging
import re
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

from src.schemas.search import ProviderEpisodeInfo
from src.schemas.ui.search import ProviderSearchInfo
from src.utils.parsing.season_mapper import title_contains_season_name

from .ai_cache import AIResponseCache
from .ai_metrics import AICallMetrics, AIMetricsCollector
from .ai_providers import get_provider_config, is_provider_supported
from .ai_prompts import (
    DEFAULT_AI_ALIAS_EXPANSION_PROMPT,
    DEFAULT_AI_ALIAS_VALIDATION_PROMPT,
    DEFAULT_AI_EPISODE_GROUP_SELECT_PROMPT,
    DEFAULT_AI_MATCH_PROMPT,
    EPISODIC_MATCH_CONSTRAINT,
    DEFAULT_AI_RECOGNITION_PROMPT,
    DEFAULT_AI_SEASON_MAPPING_PROMPT,
    DEFAULT_AI_SEASON_MATCH_PROMPT,
)

logger = logging.getLogger(__name__)
ai_responses_logger = logging.getLogger("ai_responses")


def _get_max_tokens_param(model: str, n: int, provider: str = "") -> dict:
    """根据提供商返回正确的 token 限制参数名。

    deepseek/siliconflow 等第三方兼容接口保留旧版 max_tokens；
    OpenAI 官方接口及未知接口统一使用 max_completion_tokens，
    避免新模型（gpt-4o/o4-mini 等）因参数名错误触发 400 报错。
    """
    # 已知使用旧版 max_tokens 的第三方兼容接口
    third_party_providers = ("deepseek", "siliconflow")
    if provider.lower() in third_party_providers:
        return {"max_tokens": n}
    return {"max_completion_tokens": n}

def _extract_openai_content(response) -> Optional[str]:
    """从 OpenAI 响应中安全提取内容

    某些 API（如部分兼容接口）可能返回字符串而非标准对象
    """
    # 如果响应本身就是字符串，直接返回
    if isinstance(response, str):
        logger.warning(f"OpenAI API 返回了字符串而非对象")
        return response

    # 检查是否有 choices 属性
    if not hasattr(response, 'choices') or not response.choices:
        logger.error(f"OpenAI API 响应格式异常: {type(response).__name__}")
        return None

    # 标准格式
    return response.choices[0].message.content


def _safe_json_loads(text: str, log_raw_response: bool = False) -> Optional[Dict]:
    """安全的JSON解析函数,能处理AI返回的常见错误

    Args:
        text: AI返回的文本
        log_raw_response: 是否记录原始响应到专用日志文件
    """
    if not text:
        return None

    # 可选: 记录原始响应到专用日志文件
    if log_raw_response:
        ai_responses_logger.info(f"原始响应内容:\n{text}\n{'='*80}")

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        if log_raw_response:
            ai_responses_logger.warning(f"JSON直接解析失败: {e}。尝试智能修复...")

        # 尝试从markdown代码块中提取JSON
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
        if match:
            json_str = match.group(1)
            if log_raw_response:
                ai_responses_logger.info(f"从markdown代码块提取的JSON:\n{json_str}\n{'='*80}")
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                pass

        # 尝试直接提取第一个完整的JSON对象
        match = re.search(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', text, re.DOTALL)
        if match:
            json_str = match.group(0)
            if log_raw_response:
                ai_responses_logger.info(f"提取的JSON对象:\n{json_str}\n{'='*80}")
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                pass

        if log_raw_response:
            ai_responses_logger.error(f"JSON修复失败,原始文本前500字符:\n{text[:500]}\n{'='*80}")
        return None


# --- 动态导入AI SDK ---
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    logger.debug("OpenAI SDK 未安装")

try:
    from google import genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    logger.debug("Google GenAI SDK 未安装")


class AIMatcher:
    """AI智能匹配器"""

    def __init__(
        self,
        config: Dict[str, Any],
        on_metric_record: Optional[Callable[[AICallMetrics], Awaitable[None]]] = None,
    ) -> None:
        """
        初始化AI匹配器

        Args:
            config: 配置字典,包含:
                - ai_match_provider: AI提供商 (deepseek/siliconflow/openai/gemini)
                - ai_match_api_key: API密钥
                - ai_match_base_url: Base URL (可选,Gemini不需要)
                - ai_match_model: 模型名称
                - ai_match_prompt: 自定义匹配提示词 (可选)
                - ai_recognition_prompt: 自定义识别提示词 (可选)
                - ai_alias_validation_prompt: 自定义别名验证提示词 (可选)
                - ai_log_raw_response: 是否记录原始AI响应 (可选,默认False)
                - ai_cache_enabled: 是否启用缓存 (可选,默认True)
                - ai_cache_ttl: 缓存过期时间(秒) (可选,默认3600)
        """
        # 保存完整配置以供后续使用
        self.config = config

        self.provider = config.get("ai_match_provider", "deepseek").lower()
        self.api_key = config.get("ai_match_api_key")
        self.base_url = config.get("ai_match_base_url")
        self.model = config.get("ai_match_model")
        self.log_raw_response = config.get("ai_log_raw_response", False)
        self.thinking_enabled = config.get("ai_thinking_enabled", False)
        # AI API 单次请求超时时间（秒），默认60秒；慢速推理模型可调高
        self.call_timeout: int = int(config.get("ai_call_timeout", 60))

        # 提示词配置: 直接使用传入的配置,不做任何兜底处理
        # 注意: 硬编码的DEFAULT_*_PROMPT只用于初始化数据库,不用于运行时兜底
        # 调用方应该确保在调用AIMatcher之前已经通过initialize_configs创建了配置项
        self.match_prompt = config.get("ai_match_prompt", "")
        self.recognition_prompt = config.get("ai_recognition_prompt", "")
        self.alias_validation_prompt = config.get("ai_alias_validation_prompt", "")

        if not self.api_key:
            raise ValueError("AI Matcher: API Key 未配置")

        if not self.model:
            raise ValueError("AI Matcher: 模型名称未配置")

        # 初始化监控和缓存；指标持久化由上层 AIService 通过事件回调负责。
        self.metrics = AIMetricsCollector(on_record=on_metric_record)

        cache_enabled = config.get("ai_cache_enabled", True)
        cache_ttl = config.get("ai_cache_ttl", 3600)
        self.cache = AIResponseCache(ttl_seconds=cache_ttl) if cache_enabled else None

        self.client = None
        # 是否使用 Responses API（openai provider + openai-python SDK v2+）
        self._use_responses_api: bool = False
        self._initialize_client()

    def update_prompts(self, prompt_config: Dict[str, str]):
        """
        更新提示词配置(热更新)

        Args:
            prompt_config: 提示词配置字典
        """
        if "match_prompt" in prompt_config:
            self.match_prompt = prompt_config["match_prompt"]
        if "recognition_prompt" in prompt_config:
            self.recognition_prompt = prompt_config["recognition_prompt"]
        if "alias_validation_prompt" in prompt_config:
            self.alias_validation_prompt = prompt_config["alias_validation_prompt"]

        logger.info("AI匹配器提示词已更新")

    async def get_balance(self) -> Optional[Dict[str, Any]]:
        """
        获取账户余额 (根据提供商动态查询)

        Returns:
            余额信息字典,包含:
            - currency: 货币类型 (CNY/USD)
            - total_balance: 总余额
            - granted_balance: 赠金余额 (如果提供商支持)
            - topped_up_balance: 充值余额 (如果提供商支持)

        Raises:
            ValueError: 如果提供商不支持余额查询
            Exception: 如果API调用失败
        """
        # 获取提供商配置
        provider_config = get_provider_config(self.provider)
        if not provider_config:
            raise ValueError(f"无法获取提供商配置: {self.provider}")

        # 检查是否支持余额查询
        if not provider_config.get("supportBalance"):
            raise ValueError(f"提供商 {self.provider} 不支持余额查询")

        if not OPENAI_AVAILABLE:
            raise ImportError("OpenAI SDK 未安装")

        try:
            # 获取余额API路径
            balance_api_path = provider_config.get("balanceApiPath", "/user/balance")
            url = f"{self.base_url}{balance_api_path}"

            headers = {
                "Accept": "application/json",
                "Authorization": f"Bearer {self.api_key}"
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=headers, timeout=10.0)
                response.raise_for_status()

                data = response.json()

                # 根据提供商类型解析响应
                parser_type = provider_config.get("balanceResponseParser", "deepseek")
                return self._parse_balance_response(data, parser_type)

        except httpx.HTTPStatusError as e:
            logger.error(f"{self.provider} 余额查询失败: HTTP {e.response.status_code}")
            raise Exception(f"API调用失败: {e.response.status_code}")
        except httpx.RequestError as e:
            logger.error(f"{self.provider} 余额查询网络错误: {e}")
            raise Exception(f"网络错误: {str(e)}")
        except Exception as e:
            logger.error(f"{self.provider} 余额查询异常: {e}")
            raise

    def _parse_balance_response(self, data: Dict[str, Any], parser_type: str) -> Dict[str, Any]:
        """
        解析余额响应数据

        Args:
            data: API响应数据
            parser_type: 解析器类型 (deepseek/siliconflow)

        Returns:
            标准化的余额信息字典
        """
        if parser_type == "deepseek":
            # DeepSeek 响应格式
            if not data.get("is_available"):
                raise Exception("账户余额不足或不可用")

            balance_infos = data.get("balance_infos", [])
            if not balance_infos:
                raise Exception("未返回余额信息")

            balance_info = balance_infos[0]
            return {
                "currency": balance_info.get("currency", "CNY"),
                "total_balance": balance_info.get("total_balance", "0.00"),
                "granted_balance": balance_info.get("granted_balance", "0.00"),
                "topped_up_balance": balance_info.get("topped_up_balance", "0.00")
            }

        elif parser_type == "siliconflow":
            # SiliconFlow 响应格式
            # 根据官方文档: GET /user/info 返回格式为:
            # {
            #   "code": 20000,
            #   "data": {
            #     "balance": "0.88",           // 赠金余额
            #     "chargeBalance": "88.00",    // 充值余额
            #     "totalBalance": "88.88"      // 总余额
            #   }
            # }
            user_data = data.get("data", {})
            return {
                "currency": "CNY",  # SiliconFlow 默认使用人民币
                "total_balance": user_data.get("totalBalance", "0.00"),
                "granted_balance": user_data.get("balance", "0.00"),  # balance 字段是赠金
                "topped_up_balance": user_data.get("chargeBalance", "0.00")  # chargeBalance 是充值余额
            }

        else:
            # 默认解析器 - 尝试通用格式
            return {
                "currency": data.get("currency", "CNY"),
                "total_balance": str(data.get("total_balance", "0.00")),
                "granted_balance": str(data.get("granted_balance", "0.00")),
                "topped_up_balance": str(data.get("topped_up_balance", "0.00"))
            }

    def _get_deepseek_thinking_extra(self) -> dict:
        """当 provider 为 deepseek 且启用思考模式时，返回 extra_body 参数。"""
        if self.provider == "deepseek" and self.thinking_enabled:
            return {"extra_body": {"thinking": {"type": "enabled"}}}
        return {}

    def _log_reasoning_content(self, response, method_name: str):
        """记录 DeepSeek 思考模式的 reasoning_content 到日志。"""
        if not self.log_raw_response:
            return
        try:
            reasoning = getattr(response.choices[0].message, 'reasoning_content', None)
            if reasoning:
                ai_responses_logger.info(
                    f"[{method_name}] 思考内容 (reasoning_content):\n{reasoning}\n{'='*80}"
                )
        except Exception:
            pass

    async def _call_openai_json(
        self,
        system_prompt: str,
        user_prompt: str,
        method_name: str,
        timeout: int = None,
    ) -> tuple:
        """统一封装 OpenAI JSON 调用，自动选择 Responses API 或 Chat Completions。

        返回 (content: str | None, tokens_used: int)。
        timeout 默认使用实例的 self.call_timeout（由配置项 aiCallTimeout 控制）。
        - Responses API：使用 text.format=json_object + instructions/input，
          通过 response.output_text 取回内容，不传已废弃的 max_tokens/max_completion_tokens。
        - Chat Completions：保持原有逻辑，不传 max_tokens（由模型默认值控制）。
        """
        effective_timeout = timeout if timeout is not None else self.call_timeout
        if self._use_responses_api:
            # --- Responses API 路径 ---
            response = await asyncio.to_thread(
                self.client.responses.create,
                model=self.model,
                instructions=system_prompt,
                input=user_prompt,
                temperature=0.0,
                text={"format": {"type": "json_object"}},
                timeout=effective_timeout,
                store=False,  # 不持久化，减少数据留存
            )
            self._log_reasoning_content_responses(response, method_name)
            content = response.output_text if response.output_text else None
            tokens = response.usage.total_tokens if response.usage else 0
        else:
            # --- Chat Completions 路径（兼容 deepseek/siliconflow 等第三方）---
            response = await asyncio.to_thread(
                self.client.chat.completions.create,
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.0,
                response_format={"type": "json_object"},
                timeout=effective_timeout,
                **self._get_deepseek_thinking_extra()
            )
            self._log_reasoning_content(response, method_name)
            content = _extract_openai_content(response)
            tokens = response.usage.total_tokens if hasattr(response, "usage") and response.usage else 0

        return content, tokens

    def _log_reasoning_content_responses(self, response, method_name: str):
        """记录 Responses API 响应中的推理内容（如 o 系列模型）。"""
        if not self.log_raw_response:
            return
        try:
            for item in response.output:
                if getattr(item, "type", None) == "reasoning":
                    for block in getattr(item, "summary", []):
                        text = getattr(block, "text", None)
                        if text:
                            ai_responses_logger.info(
                                f"[{method_name}] 推理内容 (reasoning):\n{text}\n{'='*80}"
                            )
        except Exception:
            pass

    def _initialize_client(self):
        """根据提供商初始化客户端"""
        try:
            # 检查提供商是否支持
            if not is_provider_supported(self.provider):
                raise ValueError(f"不支持的AI提供商: {self.provider}")

            # 获取提供商配置
            provider_config = get_provider_config(self.provider)
            if not provider_config:
                raise ValueError(f"无法获取提供商配置: {self.provider}")

            # Gemini 使用官方 SDK
            if self.provider == "gemini":
                if not GEMINI_AVAILABLE:
                    raise ImportError("Google GenAI SDK 未安装,请运行: pip install google-genai")

                self.client = genai.Client(api_key=self.api_key)
                logger.info(f"AI匹配器初始化成功: Gemini ({self.model}) - 使用官方 SDK")

            # 其他提供商使用 OpenAI 兼容接口
            else:
                if not OPENAI_AVAILABLE:
                    raise ImportError("OpenAI SDK 未安装,请运行: pip install openai")

                # 如果用户未配置Base URL,使用提供商的默认Base URL
                if not self.base_url:
                    self.base_url = provider_config.get("defaultBaseUrl")
                    logger.debug(f"使用提供商默认Base URL: {self.base_url}")

                # 初始化 OpenAI 兼容客户端 (deepseek, siliconflow, openai)
                self.client = OpenAI(
                    api_key=self.api_key,
                    base_url=self.base_url if self.base_url else None
                )
                logger.info(f"AI匹配器初始化成功: {self.provider} ({self.model}) - {self.base_url}")

                # 检测 SDK 是否支持 Responses API（openai provider 且未指定自定义 base_url）
                # openai-python v2+ 会在 client 上暴露 .responses 属性
                self._use_responses_api = (
                    self.provider == "openai"
                    and not self.base_url  # 自定义 base_url 说明是第三方兼容服务，不走 Responses API
                    and hasattr(self.client, "responses")
                )
                if self._use_responses_api:
                    logger.info("AI匹配器: 检测到 Responses API 支持，JSON 模式调用将使用新端点（/v1/responses）")

        except Exception as e:
            logger.error(f"AI匹配器初始化失败: {e}")
            raise

    async def select_best_match(
        self,
        query: Dict[str, Any],
        results: List[ProviderSearchInfo],
        favorited_info: Optional[Dict[str, bool]] = None,
        existing_info: Optional[Dict[str, bool]] = None,
        recognition_info: Optional[Dict[str, bool]] = None
    ) -> Optional[int]:
        """
        使用AI从搜索结果中选择最佳匹配

        Args:
            query: 查询信息,包含 title, season, episode, year 等
            results: 搜索结果列表
            favorited_info: 精确标记信息 {provider:mediaId -> isFavorited}
            existing_info: 库内已有源信息 {provider:mediaId -> inLibrary}
            recognition_info: 识别词命中信息 {provider:mediaId -> matchesRecognitionRule}
                （仅作认知校正，标记该结果经识别词规则转换后即用户目标作品，不改变排序优先级）

        Returns:
            最佳匹配结果的索引,如果没有合适的匹配则返回None
        """
        if not results:
            return None

        start_time = datetime.now()
        cache_hit = False

        try:
            # 构建输入数据
            results_data = []
            for idx, result in enumerate(results):
                # 检查是否被精确标记
                is_favorited = False
                if favorited_info:
                    key = f"{result.provider}:{result.mediaId}"
                    is_favorited = favorited_info.get(key, False)

                # 检查是否已存在于库内（供 AI 优先复用库内源，避免同剧不同集换源）
                in_library = False
                if existing_info:
                    key = f"{result.provider}:{result.mediaId}"
                    in_library = existing_info.get(key, False)

                # 检查是否命中识别词规则（认知校正：该结果经识别词转换后即用户目标作品）
                matches_recognition = False
                if recognition_info:
                    key = f"{result.provider}:{result.mediaId}"
                    matches_recognition = recognition_info.get(key, False)

                results_data.append({
                    "index": idx,
                    "provider": result.provider,
                    "title": result.title,
                    "type": result.type,
                    "season": result.season,
                    "year": result.year,
                    "episodeCount": result.episodeCount,
                    "isFavorited": is_favorited,
                    "inLibrary": in_library,
                    "matchesRecognitionRule": matches_recognition
                })

            # 尝试从缓存获取
            if self.cache:
                cached_result = await self.cache.get(
                    "select_best_match",
                    query=query,
                    results=results_data
                )
                if cached_result is not None:
                    cache_hit = True
                    # 旧缓存也必须校验；校验失败归为缓存失败，不冒充新的网络调用。
                    cached_index = self._validate_match_index(cached_result, len(results))
                    duration = (datetime.now() - start_time).total_seconds() * 1000

                    # 记录缓存命中
                    self.metrics.record(AICallMetrics(
                        timestamp=datetime.now(),
                        method="select_best_match",
                        success=True,
                        duration_ms=int(duration),
                        tokens_used=0,
                        model=self.model,
                        cache_hit=True
                    ))

                    return None if cached_index == -1 else cached_index

            input_data = {
                "query": query,
                "results": results_data
            }

            # 如果有剧集组等价上下文，附加额外提示
            egc = query.get("episode_group_context")
            if egc:
                cs = egc.get("custom_season")
                ce = egc.get("custom_episode")
                ts = egc.get("tmdb_season")
                te = egc.get("tmdb_episode")
                total = egc.get("season_total_episodes", 0)
                input_data["episode_group_hint"] = (
                    f"根据TMDB剧集组映射，S{cs}E{ce}(剧集组分季)等价于S{ts}E{te}(TMDB标准分季)，"
                    f"该季度共{total}集。请优先选择集数接近{total}集或标题包含第{cs}季相关信息的弹幕源。"
                )

            # 识别词认知校正提示：告诉 AI 哪些结果命中了用户的识别词规则及其真实身份。
            # why：识别词把源站标题(如"说唱巅峰对决2026")映射为入库名(如"中国新说唱 第九季")，
            # AI 若不知道这层映射，可能因标题字面差异误判 matchesRecognitionRule=true 的正确结果。
            # 注意：此为身份理解辅助，不改变排序优先级（标记/库内/源顺序优先级不变）。
            rec_hint = query.get("recognition_hint")
            if rec_hint:
                input_data["recognition_hint"] = rec_hint

            logger.info(f"AI匹配: 开始分析 {len(results)} 个搜索结果")
            logger.debug(f"查询信息: {query}")

            # 根据提供商选择不同的调用方法
            if self.provider == "gemini":
                response_data = await self._match_gemini(input_data)
            else:
                # OpenAI 兼容接口 (deepseek, siliconflow, openai)
                response_data = await self._match_openai(input_data)

            if not response_data:
                logger.warning("AI匹配: 未能获取有效响应")
                return None

            # 检查返回类型
            if not isinstance(response_data, dict):
                logger.error(f"AI匹配: 返回数据类型错误,期望dict,实际为{type(response_data).__name__}: {response_data}")
                return None

            # 解析结果
            index = response_data.get("index", -1)
            confidence = response_data.get("confidence", 0)
            reason = response_data.get("reason", "")

            if index < 0 or index >= len(results):
                logger.info(f"AI匹配: 未找到合适的匹配 (reason: {reason})")
                # 缓存负结果
                if self.cache:
                    await self.cache.set(
                        response_data,
                        "select_best_match",
                        query=query,
                        results=results_data
                    )
                return None

            selected = results[index]
            logger.info(f"AI匹配: 选择结果 #{index} - {selected.provider}:{selected.title} (置信度: {confidence}%, 理由: {reason})")

            # 缓存结果
            if self.cache:
                await self.cache.set(
                    response_data,
                    "select_best_match",
                    query=query,
                    results=results_data
                )

            return index

        except Exception as e:
            duration = (datetime.now() - start_time).total_seconds() * 1000

            # 记录失败
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(),
                method="select_best_match",
                success=False,
                duration_ms=int(duration),
                tokens_used=0,
                model=self.model,
                error=str(e),
                cache_hit=cache_hit
            ))

            logger.error(f"AI匹配过程中发生错误: {e}", exc_info=True)
            return None

    @staticmethod
    def _validate_match_index(response_data: Any, result_count: int) -> int:
        """严格校验搜索匹配响应；-1 是唯一合法的无匹配标记。"""
        if not isinstance(response_data, dict):
            raise ValueError("AI匹配响应为空、JSON无效或不是对象")
        index = response_data.get("index")
        # bool 是 int 的子类，必须排除，避免 true/false 被当作候选下标。
        if type(index) is not int or index < -1 or index >= result_count:
            raise ValueError("AI匹配响应的 index 缺失、类型错误或越界")
        return index

    async def _match_openai(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用 OpenAI 兼容接口匹配，复用统一的校验和统计边界。"""
        return await self._request_match(input_data, use_gemini=False)

    async def _match_gemini(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用 Gemini 官方接口匹配，复用统一的校验和统计边界。"""
        return await self._request_match(input_data, use_gemini=True)

    async def _request_match(
        self, input_data: Dict[str, Any], *, use_gemini: bool,
    ) -> Optional[Dict[str, Any]]:
        """完成一次搜索匹配请求；校验通过后才记成功，合法无匹配也算有效响应。"""
        if not self.client:
            return None
        start_time = datetime.now()
        tokens = 0
        error = None
        parsed_data = None
        try:
            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)
            # 排序提示可自定义，但不能覆盖识别核心给出的剧集约束。
            match_prompt = self.match_prompt
            if input_data.get("query", {}).get("episodic_intent") is True:
                match_prompt = f"{match_prompt}\n\n{EPISODIC_MATCH_CONSTRAINT}"
            if use_gemini:
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=f"{match_prompt}\n\n{user_prompt}",
                    config={"temperature": 0.0, "response_mime_type": "application/json"},
                )
                usage = getattr(response, "usage_metadata", None)
                tokens = getattr(usage, "total_token_count", 0) or 0
                content = response.text
            else:
                content, tokens = await self._call_openai_json(
                    system_prompt=match_prompt,
                    user_prompt=user_prompt,
                    method_name="select_best_match",
                )
            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)
            self._validate_match_index(parsed_data, len(input_data["results"]))
        except Exception as exc:
            error = str(exc)
            parsed_data = None
            logger.warning("AI搜索匹配调用或响应校验失败: %s", exc)

        # 请求与响应校验共用一个统计出口，避免非法索引先记成功、再记失败。
        self.metrics.record(AICallMetrics(
            timestamp=datetime.now(), method="select_best_match", success=error is None,
            duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
            tokens_used=tokens, model=self.model, error=error, cache_hit=False,
        ))
        return parsed_data

    async def recognize_title(self, title: str, year: Optional[int] = None, anime_type: str = "tv_series") -> Optional[Dict[str, Any]]:
        """
        使用AI将标题信息标准化,生成适合TMDB搜索的查询关键词

        Args:
            title: 标题字符串
            year: 年份 (可选)
            anime_type: 类型 ("tv_series" 或 "movie")

        Returns:
            标准化后的信息,包含 search_title, season, type, year 等字段
            如果识别失败则返回None
        """
        if not title:
            return None

        start_time = datetime.now()
        cache_hit = False

        try:
            # 尝试从缓存获取
            if self.cache:
                cached_result = await self.cache.get(
                    "recognize_title",
                    title=title,
                    year=year,
                    anime_type=anime_type
                )
                if cached_result is not None:
                    cache_hit = True
                    duration = (datetime.now() - start_time).total_seconds() * 1000

                    # 记录缓存命中
                    self.metrics.record(AICallMetrics(
                        timestamp=datetime.now(),
                        method="recognize_title",
                        success=True,
                        duration_ms=int(duration),
                        tokens_used=0,
                        model=self.model,
                        cache_hit=True
                    ))

                    return cached_result

            input_data = {
                "title": title,
                "year": year,
                "type": anime_type
            }
            logger.info(f"AI识别: 开始标准化标题 - {input_data}")

            # 根据提供商选择不同的调用方法
            if self.provider == "gemini":
                response_data = await self._recognize_gemini(input_data)
            else:
                # OpenAI 兼容接口 (deepseek, siliconflow, openai)
                response_data = await self._recognize_openai(input_data)

            if not response_data:
                logger.warning("AI识别: 未能获取有效响应")
                return None

            # 检查返回类型
            if not isinstance(response_data, dict):
                logger.error(f"AI识别: 返回数据类型错误,期望dict,实际为{type(response_data).__name__}: {response_data}")
                return None

            # 验证必需字段
            if "search_title" not in response_data:
                logger.error(f"AI识别: 返回数据缺少search_title字段: {response_data}")
                return None

            logger.info(f"AI识别: 标准化成功 - {response_data}")

            # 缓存结果
            if self.cache:
                await self.cache.set(
                    response_data,
                    "recognize_title",
                    title=title,
                    year=year,
                    anime_type=anime_type
                )

            return response_data

        except Exception as e:
            duration = (datetime.now() - start_time).total_seconds() * 1000

            # 记录失败
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(),
                method="recognize_title",
                success=False,
                duration_ms=int(duration),
                tokens_used=0,
                model=self.model,
                error=str(e),
                cache_hit=cache_hit
            ))

            logger.error(f"AI识别过程中发生错误: {e}", exc_info=True)
            return None

    def _record_recognition_response(
        self, content: Optional[str], tokens: int, start_time: datetime,
    ) -> Optional[Dict[str, Any]]:
        """验证标题识别响应后记录一次指标，避免把无效 JSON 计为成功。"""
        parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)
        error = None
        if not isinstance(parsed_data, dict):
            error = "AI识别响应为空、JSON无效或不是对象"
        elif not isinstance(parsed_data.get("search_title"), str) or not parsed_data["search_title"].strip():
            error = "AI识别响应缺少有效的 search_title"
        self.metrics.record(AICallMetrics(
            timestamp=datetime.now(), method="recognize_title", success=error is None,
            duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
            tokens_used=tokens, model=self.model, error=error, cache_hit=False,
        ))
        if error:
            logger.warning("%s", error)
            return None
        return parsed_data

    async def _recognize_openai(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用 OpenAI 接口识别，并根据响应有效性记录成功或失败。"""
        if not self.client:
            return None
        start_time = datetime.now()
        tokens = 0
        try:
            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)
            content, tokens = await self._call_openai_json(
                system_prompt=self.recognition_prompt,
                user_prompt=user_prompt,
                method_name="recognize_title",
            )
            # 空响应也进入统一校验，不再提前返回而漏记失败。
            return self._record_recognition_response(content, tokens, start_time)
        except Exception as exc:
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="recognize_title", success=False,
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens, model=self.model, error=str(exc), cache_hit=False,
            ))
            logger.error("OpenAI识别调用失败: %s", exc)
            return None

    async def _recognize_gemini(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用 Gemini 官方 SDK 识别，按同一规则校验响应并记录用量。"""
        if not self.client:
            return None
        start_time = datetime.now()
        tokens = 0
        try:
            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)
            full_prompt = f"{self.recognition_prompt}\n\n{user_prompt}"
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model,
                contents=full_prompt,
                config={
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                },
            )
            # 与名称转换入口一致，读取 SDK 提供的实际用量，缺失时回退为零。
            usage = getattr(response, "usage_metadata", None)
            tokens = getattr(usage, "total_token_count", 0) or 0
            return self._record_recognition_response(response.text, tokens, start_time)
        except Exception as exc:
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="recognize_title", success=False,
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens, model=self.model, error=str(exc), cache_hit=False,
            ))
            logger.error("Gemini识别调用失败: %s", exc)
            return None

    async def expand_aliases(
        self,
        title: str,
        year: Optional[int],
        media_type: str,
        existing_aliases: List[str]
    ) -> Optional[Dict[str, Any]]:
        """
        AI别名扩展 - 生成可能的别名用于搜索

        Args:
            title: 作品标题（可能是非中文）
            year: 年份
            media_type: 类型（tv_series/movie）
            existing_aliases: 已有别名列表

        Returns:
            {
                "aliases": [{"name": "别名", "confidence": "high/medium/low"}],
                "recommendedSource": "bangumi/douban"
            }
        """
        if not self.client:
            logger.warning("AI别名扩展: AI客户端未初始化")
            return None

        try:
            # 构建输入数据
            input_data = {
                "title": title,
                "year": year,
                "type": media_type,
                "existing_aliases": existing_aliases
            }

            logger.info(f"AI别名扩展: 开始生成别名 - {input_data}")

            # 根据提供商选择不同的调用方法
            if self.provider == "gemini":
                response_data = await self._expand_aliases_gemini(input_data)
            else:
                # OpenAI 兼容接口 (deepseek, siliconflow, openai)
                response_data = await self._expand_aliases_openai(input_data)

            if not response_data:
                logger.warning("AI别名扩展: 未获取到有效响应")
                return None

            # 检查返回类型
            if not isinstance(response_data, dict):
                logger.error(f"AI别名扩展: 返回数据类型错误,期望dict,实际为{type(response_data).__name__}: {response_data}")
                return None

            # 验证必需字段
            if "aliases" not in response_data or not isinstance(response_data["aliases"], list):
                logger.error(f"AI别名扩展: 返回数据缺少aliases字段或类型错误: {response_data}")
                return None

            logger.info(f"AI别名扩展: 生成成功 - {response_data}")
            return response_data

        except Exception as e:
            logger.error(f"AI别名扩展过程中发生错误: {e}", exc_info=True)
            return None

    async def _expand_aliases_openai(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用 OpenAI 接口进行别名扩展（自动选择 Responses API / Chat Completions）"""
        if not self.client:
            return None

        try:
            # 获取别名扩展提示词
            alias_expansion_prompt = self.config.get("ai_alias_expansion_prompt", "")
            if not alias_expansion_prompt:
                alias_expansion_prompt = DEFAULT_AI_ALIAS_EXPANSION_PROMPT

            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)
            content, _ = await self._call_openai_json(
                system_prompt=alias_expansion_prompt,
                user_prompt=user_prompt,
                method_name="expand_aliases",
            )

            if content is None:
                return None
            logger.debug(f"AI别名扩展原始响应: {content}")

            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)
            if parsed_data:
                logger.debug(f"解析后的数据类型: {type(parsed_data).__name__}, 内容: {parsed_data}")

            return parsed_data

        except Exception as e:
            logger.error(f"OpenAI别名扩展调用失败: {e}")
            return None

    async def _expand_aliases_gemini(self, input_data: Dict[str, Any]) -> Optional[Dict]:
        """使用Gemini官方SDK进行别名扩展"""
        if not self.client:
            return None

        try:

            # 获取别名扩展提示词
            alias_expansion_prompt = self.config.get("ai_alias_expansion_prompt", "")
            if not alias_expansion_prompt:
                alias_expansion_prompt = DEFAULT_AI_ALIAS_EXPANSION_PROMPT

            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)
            full_prompt = f"{alias_expansion_prompt}\n\n{user_prompt}"

            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model,
                contents=full_prompt,
                config={
                    "temperature": 0.0,
                    "response_mime_type": "application/json"
                }
            )

            content = response.text
            logger.debug(f"Gemini别名扩展原始响应: {content}")

            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)
            if parsed_data:
                logger.debug(f"解析后的数据类型: {type(parsed_data).__name__}, 内容: {parsed_data}")

            return parsed_data

        except Exception as e:
            logger.error(f"Gemini别名扩展调用失败: {e}")
            return None

    async def validate_aliases(
        self,
        title: str,
        year: Optional[int],
        anime_type: str,
        aliases: List[str],
        custom_prompt: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        使用AI验证并分类别名

        Args:
            title: 作品标题
            year: 年份
            anime_type: 类型 (tv_series/movie)
            aliases: 待验证的别名列表
            custom_prompt: 自定义提示词 (可选,优先级高于实例配置)

        Returns:
            {
                "nameEn": "英文名",
                "nameJp": "日文名",
                "nameRomaji": "罗马音",
                "aliasesCn": ["中文别名1", "中文别名2", "中文别名3"]
            }
            如果失败返回None
        """
        if not self.client:
            logger.error("AI客户端未初始化")
            return None

        if not aliases:
            logger.warning("别名列表为空,跳过验证")
            return None

        try:
            # 使用自定义提示词 > 实例配置 > 默认提示词
            validation_prompt = custom_prompt or self.alias_validation_prompt

            # 构建输入数据
            input_data = {
                "title": title,
                "year": year,
                "type": anime_type,
                "aliases": aliases
            }

            logger.info(f"正在使用AI验证别名: title='{title}', aliases={len(aliases)}个")
            logger.debug(f"AI别名验证输入: {input_data}")

            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)

            # 根据提供商选择不同的调用方法
            if self.provider == "gemini":
                full_prompt = f"{validation_prompt}\n\n{user_prompt}"
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=full_prompt,
                    config={
                        "temperature": 0.0,
                        "response_mime_type": "application/json"
                    }
                )
                content = response.text
            else:
                # OpenAI 接口（自动选择 Responses API / Chat Completions）
                content, _ = await self._call_openai_json(
                    system_prompt=validation_prompt,
                    user_prompt=user_prompt,
                    method_name="validate_aliases",
                )
                if content is None:
                    return None

            logger.debug(f"AI别名验证原始响应: {content}")

            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)
            if parsed_data:
                logger.info(f"AI别名验证成功: nameEn={parsed_data.get('nameEn')}, nameJp={parsed_data.get('nameJp')}, nameRomaji={parsed_data.get('nameRomaji')}, aliasesCn={len(parsed_data.get('aliasesCn', []))}个")
                logger.debug(f"解析后的数据: {parsed_data}")

            return parsed_data

        except Exception as e:
            logger.error(f"AI别名验证失败: {e}")
            return None

    async def batch_recognize_titles(
        self,
        items: List[Dict[str, Any]],
        max_concurrent: int = 5
    ) -> List[Optional[Dict[str, Any]]]:
        """
        批量识别标题(并发调用)

        Args:
            items: 待识别的项目列表,每个包含 {"title": "...", "year": 2023, "type": "tv_series"}
            max_concurrent: 最大并发数

        Returns:
            识别结果列表,与输入顺序对应
        """
        semaphore = asyncio.Semaphore(max_concurrent)

        async def recognize_with_limit(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            async with semaphore:
                return await self.recognize_title(
                    item.get("title", ""),
                    item.get("year"),
                    item.get("type") or "tv_series"
                )

        logger.info(f"批量识别: 开始处理 {len(items)} 个标题 (最大并发: {max_concurrent})")

        tasks = [recognize_with_limit(item) for item in items]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 处理异常
        processed_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(f"批量识别: 第 {i} 个项目失败: {result}")
                processed_results.append(None)
            else:
                processed_results.append(result)

        success_count = sum(1 for r in processed_results if r is not None)
        logger.info(f"批量识别: 完成 {success_count}/{len(items)} 个标题")

        return processed_results

    async def classify_media_types(self, items: List[Dict[str, Any]]) -> Dict[int, str]:
        """批量判定类型未知的搜索结果是电影还是剧集。

        源站无法明确给出类型时，搜索结果 type 为 None；这里交给 AI 依据标题、年份、
        集数、源站原始分类判断。AI 无把握的条目不返回，保持 None，由入库时兜底。

        Args:
            items: 待判定条目，每项含 index/title/year/episodeCount/sourceType。

        Returns:
            {index: "movie" | "tv_series"}，只包含 AI 明确判定的条目。
        """
        if not items or not self.client:
            return {}
        system_prompt = (
            "你是影视作品类型判定助手。根据标题、年份、集数、源站分类，判断每个条目是"
            "电影(movie，含剧场版/单部电影)还是剧集(tv_series，含番剧/电视剧/综艺/纪录片系列)。"
            "无法确定时输出 null，不要猜测。"
            '只输出 JSON：{"results":[{"index":0,"type":"movie|tv_series|null"}]}'
        )
        user_prompt = json.dumps({"items": items}, ensure_ascii=False)
        start_time = datetime.now()
        tokens = 0
        try:
            if self.provider == "gemini":
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=f"{system_prompt}\n\n{user_prompt}",
                    config={"temperature": 0.0, "response_mime_type": "application/json"},
                )
                usage = getattr(response, "usage_metadata", None)
                tokens = getattr(usage, "total_token_count", 0) or 0
                content = response.text
            else:
                content, tokens = await self._call_openai_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    method_name="classify_media_types",
                )
            data = json.loads(content) if content else {}
            valid_indexes = {item.get("index") for item in items}
            result: Dict[int, str] = {}
            for row in (data.get("results") or []) if isinstance(data, dict) else []:
                if not isinstance(row, dict):
                    continue
                index, media_type = row.get("index"), row.get("type")
                # 只接受合法索引与两种明确类型，其余一律视为未判定
                if index in valid_indexes and media_type in ("movie", "tv_series"):
                    result[index] = media_type
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="classify_media_types", success=True,
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens, model=self.model, cache_hit=False,
            ))
            return result
        except Exception as exc:
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="classify_media_types", success=False,
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens, model=self.model, error=str(exc), cache_hit=False,
            ))
            logger.warning("AI类型判定失败 (%s): %s", self.provider, exc)
            return {}

    async def select_best_season_for_title(
        self,
        title: str,
        season_options: List[Dict[str, Any]]
    ) -> Optional[int]:
        """
        使用AI从季度选项中选择最匹配的季度（V2.1.6混合策略）

        Args:
            title: 标题
            season_options: 季度选项列表，每个包含 season_number 和 name

        Returns:
            最佳季度号，如果无法确定则返回None
        """
        if not season_options or not self.client:
            return None

        try:
            # V2.1.6: 先使用算法相似度匹配
            best_confidence = 0.0
            best_season = None
            best_season_name = ""

            # 遍历所有季度选项，使用算法计算相似度
            for option in season_options:
                season_num = option.get("season_number", 0)
                season_name = option.get("name", f"第{season_num}季")
                season_aliases = option.get("aliases", [])

                # 使用算法相似度计算
                confidence = title_contains_season_name(title, season_num, season_name, season_aliases)

                if confidence > best_confidence:
                    best_confidence = confidence
                    best_season = season_num
                    best_season_name = season_name

            # 如果算法相似度达到阈值(60%)，直接返回结果
            if best_confidence >= 60.0:
                logger.info(f"算法季度匹配: '{title}' → S{best_season} ({best_season_name}) (置信度: {best_confidence:.1f}%)")
                return best_season

            # 算法相似度不足，使用AI兜底
            logger.debug(f"算法相似度不足: '{title}' (最高相似度: {best_confidence:.1f}% < 60.0%), 使用AI兜底")

            # 构建季度选项描述
            options_text = ""
            for i, option in enumerate(season_options):
                season_num = option.get("season_number", 0)
                season_name = option.get("name", f"第{season_num}季")
                season_aliases = option.get("aliases", [])
                alias_text = f" (别名: {', '.join(season_aliases)})" if season_aliases else ""
                options_text += f"{i+1}. 第{season_num}季: {season_name}{alias_text}\n"

            # 使用公共AI季度匹配提示词（仅用于 Gemini，OpenAI 路径通过 _season_match_universal 传 input_data 处理）
            _ = DEFAULT_AI_SEASON_MATCH_PROMPT.format(
                title=title,
                options_text=options_text
            )

            # 调用AI
            response_data = await self._season_match_universal({"title": title, "options": season_options})

            if not response_data:
                return None

            # 解析AI响应
            ai_response = response_data.get("response", "").strip()

            # 尝试提取数字
            match = re.search(r'\d+', ai_response)
            if match:
                selected_season = int(match.group(0))
                # 验证选择的季度是否在选项中
                for option in season_options:
                    if option.get("season_number") == selected_season:
                        logger.info(f"AI季度匹配: '{title}' → S{selected_season}")
                        return selected_season

            logger.debug(f"AI季度匹配: '{title}' → 无法解析响应: {ai_response}")
            return None

        except Exception as e:
            logger.error(f"AI季度匹配失败: {e}")
            return None

    async def select_metadata_result(
        self,
        title: str,
        year: Optional[int],
        candidates: List[Dict[str, Any]],
        season: Optional[int] = None,
        custom_prompt: Optional[str] = None
    ) -> Optional[int]:
        """
        使用AI从元数据搜索结果中选择最佳匹配(通用方法)

        Args:
            title: 查询标题
            year: 年份(可选)
            candidates: 元数据候选结果列表,每个包含:
                - source: 元数据源 ('tmdb', 'tvdb', etc.)
                - id: 源的ID
                - title: 标题
                - original_title: 原标题
                - year: 年份
                - overview: 简介
            season: 季度号(可选)
            custom_prompt: 自定义提示词(可选,优先级高于默认提示词)

        Returns:
            最佳匹配结果的索引,如果没有合适的匹配则返回None
        """
        if not candidates:
            return None

        if not self.client:
            logger.warning("AI客户端未初始化,使用简单规则选择")
            return 0  # 返回第一个结果

        try:
            # 使用自定义提示词或默认提示词
            system_prompt = custom_prompt or DEFAULT_AI_SEASON_MAPPING_PROMPT

            # 构建用户输入
            input_data = {
                "query": {
                    "title": title,
                    "year": year
                },
                "results": []
            }

            # 如果指定了季度,添加到查询中
            if season is not None:
                input_data["query"]["season"] = season

            for idx, candidate in enumerate(candidates):
                result_data = {
                    "index": idx,
                    "source": candidate.get("source", "unknown"),
                    "id": candidate.get("id"),
                    "title": candidate.get("title"),
                    "year": candidate.get("year")
                }

                # 添加原标题(如果不同)
                original_title = candidate.get("original_title")
                if original_title and original_title != candidate.get("title"):
                    result_data["original_title"] = original_title

                # 添加简介(截取前150字符)
                overview = candidate.get("overview")
                if overview:
                    result_data["overview"] = overview[:150] + ("..." if len(overview) > 150 else "")

                input_data["results"].append(result_data)

            logger.info(f"AI元数据匹配: 开始分析 {len(candidates)} 个候选结果")

            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)

            # 根据提供商选择不同的调用方法
            if self.provider == "gemini":
                full_prompt = f"{system_prompt}\n\n{user_prompt}"
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=full_prompt,
                    config={
                        "temperature": 0.0,
                        "response_mime_type": "application/json"
                    }
                )
                content = response.text
            else:
                # OpenAI 接口（自动选择 Responses API / Chat Completions）
                content, _ = await self._call_openai_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    method_name="metadata_match",
                )
                if self.log_raw_response:
                    ai_responses_logger.info(f"[元数据匹配] 原始响应: {content}")

            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)

            if not parsed_data:
                logger.warning("AI元数据匹配: 未能解析响应")
                return 0  # 返回第一个结果

            # 解析结果
            index = parsed_data.get("index", -1)
            confidence = parsed_data.get("confidence", 0)
            reason = parsed_data.get("reason", "")

            if index < 0 or index >= len(candidates):
                logger.info(f"AI元数据匹配: 未找到合适的匹配 (reason: {reason})")
                return 0  # 返回第一个结果

            selected = candidates[index]
            logger.info(f"AI元数据匹配: 选择结果 #{index} - {selected.get('source')}:{selected.get('title')} (ID: {selected.get('id')}, 置信度: {confidence}%, 理由: {reason})")

            return index

        except Exception as e:
            logger.error(f"AI元数据匹配过程中发生错误: {e}", exc_info=True)
            return 0  # 返回第一个结果

    async def _season_match_universal(self, input_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """通用季度匹配函数，支持所有AI提供商"""
        try:
            title = input_data.get("title", "")
            options = input_data.get("options", [])

            # 构建季度选项描述，包含别名
            options_text = ""
            for i, option in enumerate(options):
                season_num = option.get("season_number", 0)
                season_name = option.get("name", f"第{season_num}季")
                season_aliases = option.get("aliases", [])

                # 构建包含别名的描述
                alias_text = f" (别名: {', '.join(season_aliases)})" if season_aliases else ""
                options_text += f"{i+1}. 第{season_num}季: {season_name}{alias_text}\n"

            # 使用公共AI季度匹配提示词
            season_match_prompt = DEFAULT_AI_SEASON_MATCH_PROMPT.format(
                title=title,
                options_text=options_text
            )

            # 根据提供商调用不同的API
            if self.provider == "gemini":
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=season_match_prompt
                )
                ai_response = response.text.strip()
            else:
                # OpenAI 接口：季度匹配返回纯文本数字，不需要 JSON 模式；
                # 使用 Chat Completions（带 max_tokens 限制加速响应），按提供商选择参数名
                response = await asyncio.to_thread(
                    self.client.chat.completions.create,
                    model=self.model,
                    messages=[
                        {"role": "system", "content": "你是一个专业的季度识别助手，擅长分析动漫标题中的季度信息。"},
                        {"role": "user", "content": season_match_prompt}
                    ],
                    temperature=0.1,
                    **_get_max_tokens_param(self.model, 50, provider=self.provider),
                    **self._get_deepseek_thinking_extra()
                )
                self._log_reasoning_content(response, "season_match")
                content = _extract_openai_content(response)
                if content is None:
                    return None
                ai_response = content.strip()

            return {"response": ai_response}

        except Exception as e:
            logger.error(f"季度匹配失败 ({self.provider}): {e}")
            return None



    async def select_best_episode_group(
        self,
        title: str,
        season: Optional[int],
        episode: Optional[int],
        episode_groups: List[Dict[str, Any]]
    ) -> Optional[int]:
        """
        使用混合策略（算法优先+AI兜底）从TMDB剧集组列表中选择最佳剧集组。

        Args:
            title: 作品标题
            season: 季度号(可选)
            episode: 集数号(可选)
            episode_groups: TMDB剧集组列表，每个包含 id, name, type, groupCount, episodeCount 等

        Returns:
            选中的group在列表中的索引，如果无法确定则返回None
        """
        if not episode_groups:
            return None

        # 如果只有一个剧集组，直接选择
        if len(episode_groups) == 1:
            logger.info(f"剧集组选择: '{title}' 仅有1个剧集组 '{episode_groups[0].get('name')}', 直接选择")
            return 0

        # === 算法优先策略 ===

        # 策略1: 优先查找名为 "Seasons" 的剧集组
        for i, g in enumerate(episode_groups):
            group_name = g.get("name", "").lower()
            if "seasons" in group_name:
                logger.info(f"剧集组选择(算法): '{title}' → 找到'Seasons'剧集组: {g.get('name')} (index={i})")
                return i

        # 策略2: 仅有1个 type=1 (播出顺序) 的剧集组时直接选择
        type1_groups = [(i, g) for i, g in enumerate(episode_groups) if g.get("type") == 1]
        if len(type1_groups) == 1:
            idx, grp = type1_groups[0]
            logger.info(f"剧集组选择(算法): '{title}' → 唯一type=1剧集组: {grp.get('name')} (index={idx})")
            return idx

        # 策略3: 如果有明确的季度信息，尝试名称匹配
        if season is not None and season > 1:
            season_keywords = [f"season {season}", f"第{season}季", f"s{season}", f"season{season}"]
            for i, g in enumerate(episode_groups):
                group_name = g.get("name", "").lower()
                for kw in season_keywords:
                    if kw in group_name:
                        logger.info(f"剧集组选择(算法): '{title}' → 名称匹配季度{season}: {g.get('name')} (index={i})")
                        return i

        # === AI 兜底 ===
        if not self.client:
            # 没有AI客户端，回退到选择 type=1 中 episodeCount 最多的
            if type1_groups:
                best_idx, best_grp = max(type1_groups, key=lambda x: x[1].get("episodeCount", 0))
                logger.info(f"剧集组选择(回退): '{title}' → type=1中集数最多: {best_grp.get('name')} (index={best_idx})")
                return best_idx
            logger.warning(f"剧集组选择: '{title}' → 无AI客户端且无type=1组，无法选择")
            return None

        try:
            logger.info(f"剧集组选择(AI): '{title}' → 算法无法确定，使用AI从{len(episode_groups)}个组中选择")

            # 构建AI输入
            groups_for_ai = []
            for i, g in enumerate(episode_groups):
                groups_for_ai.append({
                    "index": i,
                    "id": g.get("id", ""),
                    "name": g.get("name", ""),
                    "type": g.get("type", 0),
                    "groupCount": g.get("groupCount", 0),
                    "episodeCount": g.get("episodeCount", 0),
                    "description": g.get("description", "")[:100],
                })

            input_data = {
                "title": title,
                "season": season,
                "episode": episode,
                "episode_groups": groups_for_ai,
            }

            # 优先使用配置服务提供的自定义提示词，空配置保留默认行为。
            system_prompt = self.config.get("ai_episode_group_prompt") or DEFAULT_AI_EPISODE_GROUP_SELECT_PROMPT
            user_prompt = json.dumps(input_data, ensure_ascii=False, indent=2)

            # 根据提供商调用不同的API
            if self.provider == "gemini":
                full_prompt = f"{system_prompt}\n\n{user_prompt}"
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=full_prompt,
                    config={
                        "temperature": 0.0,
                        "response_mime_type": "application/json"
                    }
                )
                content = response.text
            else:
                # OpenAI 接口（自动选择 Responses API / Chat Completions）
                content, _ = await self._call_openai_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    method_name="episode_group_select",
                )
                if content is None:
                    logger.warning(f"剧集组选择(AI): '{title}' → AI返回空内容")
                    return None

            if self.log_raw_response:
                ai_responses_logger.info(f"[剧集组选择] 原始响应: {content}")

            parsed_data = _safe_json_loads(content, log_raw_response=self.log_raw_response)

            if not parsed_data:
                logger.warning(f"剧集组选择(AI): '{title}' → 无法解析AI响应")
                return None

            index = parsed_data.get("index", -1)
            confidence = parsed_data.get("confidence", 0)
            reason = parsed_data.get("reason", "")

            if index < 0 or index >= len(episode_groups):
                logger.info(f"剧集组选择(AI): '{title}' → AI未找到合适的组 (reason: {reason})")
                return None

            selected = episode_groups[index]
            logger.info(f"剧集组选择(AI): '{title}' → 选择 #{index} '{selected.get('name')}' (置信度: {confidence}%, 理由: {reason})")
            return index

        except Exception as e:
            logger.error(f"剧集组选择(AI)失败: {e}", exc_info=True)
            return None


    async def convert_title(self, title: str, custom_prompt: Optional[str] = None) -> Optional[str]:
        """转换为官方中文标题，复用共享客户端并记录调用耗时和用量。"""
        if not self.client or not title.strip():
            return None

        system_prompt = custom_prompt or (
            "请将以下非中文标题翻译为其官方中文名称。如果是日本动漫/电视剧，"
            "请提供其官方中文译名。只返回中文名称，不要其他内容。"
        )
        user_prompt = f"标题: {title}"
        start_time = datetime.now()
        tokens_used = 0
        try:
            # 名称转换要求纯文本，不复用强制 JSON 输出的匹配接口。
            if self.provider == "gemini":
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.models.generate_content,
                        model=self.model,
                        contents=f"{system_prompt}\n\n{user_prompt}",
                    ),
                    timeout=self.call_timeout,
                )
                content = response.text
                usage = getattr(response, "usage_metadata", None)
                tokens_used = getattr(usage, "total_token_count", 0) or 0
            elif self._use_responses_api:
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.responses.create,
                        model=self.model,
                        instructions=system_prompt,
                        input=user_prompt,
                        timeout=self.call_timeout,
                        store=False,
                    ),
                    timeout=self.call_timeout,
                )
                self._log_reasoning_content_responses(response, "convert_title")
                content = response.output_text
                tokens_used = response.usage.total_tokens if response.usage else 0
            else:
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.chat.completions.create,
                        model=self.model,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        timeout=self.call_timeout,
                        **self._get_deepseek_thinking_extra(),
                    ),
                    timeout=self.call_timeout,
                )
                self._log_reasoning_content(response, "convert_title")
                content = _extract_openai_content(response)
                usage = getattr(response, "usage", None)
                tokens_used = getattr(usage, "total_tokens", 0) or 0

            content = content.strip() if isinstance(content, str) else ""
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="convert_title", success=bool(content),
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens_used, model=self.model,
                error=None if content else "AI名称转换返回空响应",
            ))
            return content or None
        except Exception as exc:
            self.metrics.record(AICallMetrics(
                timestamp=datetime.now(), method="convert_title", success=False,
                duration_ms=int((datetime.now() - start_time).total_seconds() * 1000),
                tokens_used=tokens_used, model=self.model,
                error="AI名称转换超时" if isinstance(exc, asyncio.TimeoutError) else str(exc),
            ))
            logger.warning("AI名称转换失败: %s", exc)
            return None


    async def generate_regex(self, description: str, existing_regex: str = "", context: str = "") -> Optional[str]:
        """使用 AI 根据自然语言描述生成或合并正则表达式。"""
        if not self.client:
            return None

        # 根据 context 生成场景说明
        context_hints = {
            "episode_blacklist": (
                "应用场景：视频平台的分集标题黑名单过滤。\n"
                "目的是过滤掉非正片内容（如预告、花絮、特辑、宣传片等），保留正片分集。\n"
                "用户输入的可能是某个具体标题作为例子，你需要提取其中的关键特征词生成通用规则，\n"
                "而不是直接匹配该具体标题。\n"
                "例如：用户输入'用格莱美慢镜头打开《蜜语纪》'，应提取'慢镜头|打开'等特征词，\n"
                "而不是匹配整个标题。\n"
            ),
            "danmaku_blacklist": (
                "应用场景：弹幕内容黑名单过滤。\n"
                "目的是过滤掉弹幕中的垃圾信息（如广告、刷屏、无意义内容等）。\n"
                "应生成能匹配一类弹幕的通用规则，而非精确匹配单条弹幕。\n"
            ),
            "webhook_filter": (
                "应用场景：Webhook 媒体标题过滤。\n"
                "目的是过滤或匹配特定类型的媒体标题（如过滤纪录片、新闻节目等）。\n"
                "应生成匹配一类标题特征的通用规则。\n"
            ),
            "recognition_rules": (
                "应用场景：弹幕服务器的自定义识别词配置（不是正则表达式，是专用DSL语法）。\n"
                "这是一个多行文本配置，每行一条规则，注意 => <> >> && 符号左右必须有空格。\n\n"
                "【搜索预处理规则（在搜索前执行）】\n"
                "- 屏蔽词：BLOCK:关键词（标题包含该词则跳过搜索）\n"
                "- 简单替换：旧标题 => 新标题（搜索时将标题替换）\n"
                "- 集数偏移：前定位词 <> 后定位词 >> EP偏移（通过定位词提取集数并偏移）\n"
                "  例：第 <> 话 >> EP-1 / Episode <> : >> EP+5\n"
                "- 复合格式：被替换词 => 替换词 && 前定位词 <> 后定位词 >> EP偏移（同时替换标题和偏移集数）\n"
                "- 季度预处理：标题 => {<search_season=8>}（指定搜索时使用的季度）\n\n"
                "【入库后处理规则（匹配后执行）】\n"
                "- 季度偏移：标题 => {[title=正确标题;season_offset=1>8]}（替换标题并映射季度）\n"
                "- 源特定偏移：标题 => {[source=tencent;title=正确标题;season_offset=9>13]}（限定特定源）\n"
                "- 通用季度偏移：标题 => {[title=正确标题;season_offset=*+4]}（所有季+4）\n"
                "- 元数据替换：标题 => {[tmdbid=12345;type=tv;s=1;e=1]}（直接指定TMDB ID，也支持doubanid）\n"
                "- 部分集数偏移：标题 => {[ep_range=1-12;ep_offset=+12]}（只对范围内集数偏移）\n"
                "  ep_range=13-* 表示第13集及之后无上限\n"
                "  可加 source=bilibili 限定只对特定源生效\n"
                "  例：某动画 => {[ep_range=1-24;ep_offset=-24;source=bilibili]}\n\n"
                "【偏移格式参考】\n"
                "- 季度偏移：1>8(映射) 1+7(加法) 9-1(减法) *+4(所有季+4) *>1(所有季改为1)\n"
                "- 集偏移运算：EP+1(加1) EP-1(减1) 2*EP(翻倍) 2*EP-1(翻倍减1)\n"
                "- 部分集偏移范围：ep_range=1-12(第1~12集) ep_range=13-*(第13集起无上限)\n\n"
                "【注意】\n"
                "- # 开头的行是注释，空行会被忽略\n"
                "- 不要输出正则表达式，要输出上述 DSL 语法的规则\n"
                "- => <> >> && 符号左右必须有空格\n"
            ),
        }
        scene_hint = context_hints.get(context, "")

        if context == "recognition_rules":
            # 识别词配置 — 专用 DSL，不是正则
            base_role = "你是一个弹幕服务器识别词配置助手。用户会描述需求，你需要按照专用 DSL 语法生成配置规则。"
            output_rule = "只输出配置规则文本，不要任何解释、代码块标记或前后缀。每行一条规则，# 开头为注释。"
            if existing_regex.strip():
                system_prompt = f"{base_role}\n\n{scene_hint}\n{output_rule}\n不要删除或修改任何现有规则，只在合适位置添加新规则。"
                user_prompt = f"当前配置：\n{existing_regex}\n\n请将以下需求融合进去：\n{description}"
            else:
                system_prompt = f"{base_role}\n\n{scene_hint}\n{output_rule}"
                user_prompt = f"请根据以下需求生成识别词配置：\n{description}"
        elif existing_regex.strip():
            system_prompt = (
                "你是一个正则表达式编辑助手。用户会提供当前已有的正则表达式和新的过滤需求，"
                "你需要将新规则融合到现有正则中，输出完整的合并后正则表达式。\n\n"
                + (f"{scene_hint}\n" if scene_hint else "")
                + "规则：\n"
                "1. 只输出合并后的完整正则表达式，不要任何解释、代码块标记或前后缀\n"
                "2. 严格保持现有正则的格式风格和结构不变（如 ^...$|^...$ 的行锚定风格、多行格式等）\n"
                "3. 新增的规则必须与现有格式完全一致，融合到正确的位置\n"
                "4. 不要删除或修改任何现有规则，只添加新内容\n"
                "5. 不区分大小写（调用方会加 re.IGNORECASE）\n"
                "6. 不要重复已有的规则\n"
                "7. 提取用户描述中的关键特征词生成通用规则，不要精确匹配用户给出的具体示例文本\n"
            )
            user_prompt = f"当前正则表达式：\n{existing_regex}\n\n请将以下需求融合进去：\n{description}"
        else:
            system_prompt = (
                "你是一个正则表达式生成助手。用户会用自然语言描述想要过滤/匹配的内容，"
                "你需要生成对应的正则表达式。\n\n"
                + (f"{scene_hint}\n" if scene_hint else "")
                + "规则：\n"
                "1. 只输出正则表达式本身，不要任何解释、代码块标记或前后缀\n"
                "2. 多个规则之间用 | 分隔（OR 关系）\n"
                "3. 不区分大小写（调用方会加 re.IGNORECASE）\n"
                "4. 保持简洁，不要过度复杂化\n"
                "5. 提取用户描述中的关键特征词生成通用规则，不要精确匹配用户给出的具体示例文本\n"
            )
            user_prompt = f"请根据以下描述生成正则表达式：\n{description}"

        try:
            if self.provider == "gemini":
                response = await asyncio.to_thread(
                    self.client.models.generate_content,
                    model=self.model,
                    contents=f"{system_prompt}\n\n{user_prompt}"
                )
                content = response.text.strip() if response.text else None
            else:
                # OpenAI 接口：正则生成返回纯文本，不需要 JSON 模式；
                # 按提供商选择正确的 token 参数名
                response = await asyncio.to_thread(
                    self.client.chat.completions.create,
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt}
                    ],
                    temperature=0.0,
                    **_get_max_tokens_param(self.model, 4096, provider=self.provider),
                    **self._get_deepseek_thinking_extra()
                )
                self._log_reasoning_content(response, "generate_regex")
                content = _extract_openai_content(response)

            if not content:
                return None

            # 清理 AI 返回中可能包含的代码块标记
            content = content.strip().strip('`').strip()
            if content.startswith('regex'):
                content = content[5:].strip()

            logger.info(f"AI 正则生成: '{description}' → {content}")
            return content

        except Exception as e:
            logger.error(f"AI 正则生成失败: {e}", exc_info=True)
            return None
