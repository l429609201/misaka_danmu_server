//! 编辑统计、独立时间轴合并与播放校时；不访问 Python 业务对象。
use pyo3::prelude::*;
use std::collections::{BinaryHeap, HashMap};

type Counts = Vec<(String, usize)>;
type Density = (f64, f64, Counts, HashMap<i64, usize>, Vec<usize>);
type Source = (Vec<(f64, String)>, f64);
type Correction = Option<(f64, Option<(f64, f64)>)>;

#[pyfunction]
fn density(py: Python<'_>, rows: Vec<(f64, String)>) -> Option<Density> {
    py.detach(move || {
        let mut sources = Counts::new();
        let mut positions = HashMap::new();
        let mut minutes = HashMap::new();
        // 仅需最早 100 条；相同时间按原序号保留。
        let mut preview = BinaryHeap::new();
        let mut start = rows.first().map_or(0., |r| r.0);
        let mut end = start;
        for (i, (time, p)) in rows.iter().enumerate() {
            if !time.is_finite() || time.abs() > 1e12 {
                return None;
            }
            start = start.min(*time);
            end = end.max(*time);
            // 编辑器沿用最后一对括号，不能改用播放端的首个来源标签。
            let name = match (p.rfind('['), p.rfind(']')) {
                (Some(a), Some(b)) => p.get(a + 1..b).unwrap_or(""),
                _ => "unknown",
            };
            let index = *positions.entry(name).or_insert_with(|| {
                sources.push((name.to_owned(), 0));
                sources.len() - 1
            });
            sources[index].1 += 1;
            // 整秒先向下取整，避免浮点除法将分钟边界前一刻推入下一桶。
            *minutes
                .entry((time.floor() as i64).div_euclid(60))
                .or_default() += 1;
            // 将有限浮点数映射为有序整数，正负零在 Python 中相等。
            let key = if *time < 0. {
                !time.to_bits()
            } else {
                time.abs().to_bits() | (1 << 63)
            };
            // 常见输入已按时间排序，晚于堆顶的行不再入堆。
            if preview.len() < 100 {
                preview.push((key, i));
            } else if (key, i) < *preview.peek()? {
                *preview.peek_mut()? = (key, i);
            }
        }
        let indices = preview
            .into_sorted_vec()
            .into_iter()
            .map(|(_, i)| i)
            .collect();
        Some((start, end, sources, minutes, indices))
    })
}

#[pyfunction]
fn merge_sources(
    py: Python<'_>,
    sources: Vec<Source>,
    deduplicate: bool,
) -> Option<Vec<(usize, usize, f64, String)>> {
    py.detach(move || {
        // 所有来源都要参与校时，按实际行数预留空间，避免搬移字符串描述符。
        let count = sources.iter().map(|(items, _)| items.len()).sum();
        let mut rows = Vec::with_capacity(count);
        let mut refs = Vec::with_capacity(count);
        for (source, (items, offset)) in sources.into_iter().enumerate() {
            if !offset.is_finite() {
                return None;
            }
            for (index, (time, text)) in items.into_iter().enumerate() {
                rows.push((time + offset, text));
                refs.push((source, index));
            }
        }
        // 复用原有的十分之一秒去重与稳定排序，写回时才格式化毫秒。
        let order = crate::edit::order(&rows, deduplicate)?;
        Some(
            order
                .into_iter()
                .map(|i| {
                    let time = rows[i].0;
                    (refs[i].0, refs[i].1, time, format!("{time:.3}"))
                })
                .collect(),
        )
    })
}

#[pyfunction]
fn playback_timing(
    py: Python<'_>,
    attrs: Vec<String>,
    corrections: Vec<Correction>,
) -> Option<Vec<String>> {
    py.detach(move || {
        if attrs.len() != corrections.len() {
            return None;
        }
        attrs
            .into_iter()
            .zip(corrections)
            .map(|(p, correction)| {
                let Some((offset, scale)) = correction else {
                    return Some(p);
                };
                if offset == 0. {
                    return Some(p);
                }
                let Some((stamp, rest)) = p.split_once(',') else {
                    return Some(p);
                };
                // Python 兼容下划线、非 ASCII 数字及极端指数；失败时整批交回参考实现。
                let seconds = stamp.parse::<f64>().ok()?;
                if !seconds.is_finite() || seconds < 0. {
                    return Some(p);
                }
                let time = if let Some((src, dst)) = scale {
                    if !(1e-50..=1e50).contains(&src)
                        || !(1e-50..=1e50).contains(&dst)
                        || (seconds != 0. && !(1e-50..=1e50).contains(&seconds))
                    {
                        return None;
                    }
                    seconds * (dst / src)
                } else {
                    (seconds + offset).max(0.)
                };
                time.is_finite().then(|| format!("{time:.3},{rest}"))
            })
            .collect()
    })
}

/// 集中注册批量计算接口。
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(density, m)?)?;
    m.add_function(wrap_pyfunction!(merge_sources, m)?)?;
    m.add_function(wrap_pyfunction!(playback_timing, m)?)?;
    Ok(())
}
