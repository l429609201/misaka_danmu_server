//! 搜索过滤及文件名后备匹配；不替换 OpenCC 词典或相似度算法。
use pyo3::prelude::*;
use std::collections::HashMap;

type MatchRow = (u8, bool, Option<bool>, Option<bool>);

#[pyfunction]
fn normalize_search_titles(py: Python<'_>, mut titles: Vec<String>) -> Vec<String> {
    py.detach(move || {
        for title in &mut titles {
            // 只移除括号符号，保留「【我推的孩子】 第二季」里的作品名。
            title.retain(|c| !matches!(c, '【' | '】' | '[' | ']' | '（' | '）' | '(' | ')'));
            // Python str.strip 还将四个分隔控制码视为空白。
            let space = |c: char| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}');
            title.truncate(title.trim_end_matches(space).len());
            let start = title.len() - title.trim_start_matches(space).len();
            title.drain(..start);
        }
        titles
    })
}

fn score(total: usize, lcs: usize) -> u8 {
    if total == 0 {
        return 100;
    }
    // 与 RapidFuzz 的归一化 Indel 距离及 thefuzz 的银行家舍入一致。
    ((1.0 - (total - 2 * lcs) as f64 / total as f64) * 100.0).round_ties_even() as u8
}

// 按 Unicode 码点计算最长公共子序列，复用同一查询的字符位图。
fn ratios(query: &str, titles: &[String]) -> Vec<u8> {
    let n = query.chars().count();
    if n <= 64 {
        // 单字即可覆盖查询时，省去分块、进位和每个字符的单独堆分配。
        let mut positions = HashMap::<char, u64>::with_capacity(n);
        for (i, c) in query.chars().enumerate() {
            *positions.entry(c).or_default() |= 1 << i;
        }
        return titles
            .iter()
            .map(|title| {
                let mut state = 0u64;
                let mut total = n;
                for ch in title.chars() {
                    total += 1;
                    if let Some(mask) = positions.get(&ch) {
                        let x = state | mask;
                        state = x & !x.wrapping_sub((state << 1) | 1);
                    }
                }
                score(total, state.count_ones() as usize)
            })
            .collect();
    }
    let mut positions = HashMap::<char, Vec<(usize, u64)>>::new();
    for (i, c) in query.chars().enumerate() {
        let chunks = positions.entry(c).or_default();
        if chunks.last().map(|x| x.0) != Some(i / 64) {
            chunks.push((i / 64, 0));
        }
        chunks.last_mut().unwrap().1 |= 1 << (i % 64);
    }
    let mut state = vec![0u64; n.div_ceil(64)];
    titles
        .iter()
        .map(|title| {
            state.fill(0);
            let mut total = n;
            for ch in title.chars() {
                total += 1;
                let Some(chunks) = positions.get(&ch) else {
                    continue;
                };
                let (mut shift, mut borrow, mut next) = (1u64, false, 0);
                for (i, word) in state.iter_mut().enumerate() {
                    let mask = if next < chunks.len() && chunks[next].0 == i {
                        next += 1;
                        chunks[next - 1].1
                    } else {
                        0
                    };
                    let x = *word | mask;
                    let y = (*word << 1) | shift;
                    shift = *word >> 63;
                    let (d, b1) = x.overflowing_sub(y);
                    let (d, b2) = d.overflowing_sub(borrow as u64);
                    borrow = b1 || b2;
                    *word = x & !d;
                }
            }
            let lcs: usize = state.iter().map(|w| w.count_ones() as usize).sum();
            score(total, lcs)
        })
        .collect()
}

#[pyfunction(signature = (rows, query=None, titles=None))]
fn fallback_match_scores(
    py: Python<'_>,
    mut rows: Vec<MatchRow>,
    query: Option<String>,
    titles: Option<Vec<String>>,
) -> Option<Vec<i32>> {
    py.detach(move || {
        if query.is_some() != titles.is_some() {
            return None;
        }
        if let (Some(q), Some(names)) = (query, titles) {
            if names.len() != rows.len() {
                return None;
            }
            for (row, ratio) in rows.iter_mut().zip(ratios(&q, &names)) {
                row.0 = ratio;
            }
        }
        Some(
            rows.into_iter()
                .map(|(ratio, kind, year, season)| {
                    // 缺失的年份或季度不计分，与明确不匹配区分。
                    i32::from(ratio)
                        + i32::from(kind) * 1000
                        + year.map_or(0, |same| if same { 50 } else { -200 })
                        + season.map_or(0, |same| if same { 500 } else { -500 })
                })
                .collect(),
        )
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("BATCH_TITLE_RATIO", true)?;
    m.add_function(wrap_pyfunction!(normalize_search_titles, m)?)?;
    m.add_function(wrap_pyfunction!(fallback_match_scores, m)?)
}
