"""播放历史列表的纯数据转换，数据库快照与缓存由播放流程负责。"""

from datetime import datetime


def updated_play_history(history: list[dict], episode: dict) -> list[dict]:
    """按作品去重，保留刷新指令 #A 到 #E 使用的最近五部作品。"""
    record = {key: episode[key] for key in ('animeId', 'animeTitle', 'imageUrl', 'localImagePath')}
    record['updateTime'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    prior = [h for h in history if h.get('animeId') != episode['animeId']]
    return [record, *prior[:4]]
