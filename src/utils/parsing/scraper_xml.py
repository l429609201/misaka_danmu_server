"""源站弹幕 XML 的严格解析和非法字符回退。"""
import logging
from xml.etree import ElementTree

from src.utils.diagnostics.telemetry import download_timer
from src.utils.misc.common import clean_xml_string


@download_timer('parseMs')
def parse_scraper_xml(text: str, logger: logging.Logger) -> ElementTree.Element:
    """优先解析原文；仅在失败且含 XML 非法字符时清理并重试一次。"""
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError:
        cleaned = clean_xml_string(text)
        if cleaned == text:
            raise
        root = ElementTree.fromstring(cleaned)
        logger.warning("源站弹幕 XML 已移除 %d 个非法字符，重新解析成功", len(text) - len(cleaned))
        return root
