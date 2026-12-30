"""搜索前置过滤的语言判定与字符特征。"""


def is_cjk_dominant(text: str) -> bool:
    """按原规则统计汉字、假名与韩文音节的比例。"""
    count = sum(1 for c in text if '\u4e00' <= c <= '\u9fff' or '\u3040' <= c <= '\u30ff'
                or '\uac00' <= c <= '\ud7af')
    return count > len(text) * 0.3


def candidate_masks(titles: list[str], aliases: list[str]) -> list[tuple[int, int]]:
    """仅在本批次复用别名特征，按标题返回长度与字符排除位图。"""
    features = [(len(a), is_cjk_dominant(a), set(a)) for a in aliases]
    masks = []
    for title in titles:
        lang, chars = is_cjk_dominant(title), set(title)
        lengths = disjoint = 0
        for i, (size, other, symbols) in enumerate(features):
            if abs(len(title) - size) > max(size, 20):
                lengths |= 1 << i
            elif lang == other and chars.isdisjoint(symbols):
                disjoint |= 1 << i
        masks.append((lengths, disjoint))
    return masks
