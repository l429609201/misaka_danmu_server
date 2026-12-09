// 只匹配实际存在的集号，不展开区间，避免超大范围分配无用数组。
export function parseEpisodeRanges(value) {
  return value.normalize('NFKC').split(/[,、]/).map(part => {
    const match = /^(\d+)(?:\s*[-~–至]\s*(\d+))?$/.exec(part.trim())
    if (!match) return null
    const start = Number(match[1]), end = Number(match[2] ?? match[1])
    return Number.isSafeInteger(start) && Number.isSafeInteger(end) && start >= 1 && end >= start ? [start, end] : null
  })
}

export function matchingEpisodes(rows, ranges) {
  return rows.filter(row => ranges.some(([a, b]) => row.episodeIndex >= a && row.episodeIndex <= b))
}
