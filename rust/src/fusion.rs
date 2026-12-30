//! 编辑统计、独立时间轴合并与播放校时；不访问 Python 业务对象。
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PyString};
use std::collections::{BinaryHeap, HashMap, HashSet};
use std::fmt::Write;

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

type MergeInput<'py> = Vec<(Bound<'py, PyList>, f64)>;
const MERGE_BATCH: usize = 4096;

// 使用先分配的批次槽保存不可变文本；每批完成后可立即离锁去重，已借用的批次不再修改。
fn dedup_batch<'a>(
    py: Python<'_>,
    times: &[f64],
    texts: &'a [PyBackedStr],
    seen: &mut HashSet<(u64, &'a str)>,
    order: &mut Vec<usize>,
) {
    let start = times.len() - texts.len();
    py.detach(|| {
        for (i, (time, text)) in times[start..].iter().zip(texts).enumerate() {
            // 乘十后恰好落在半格时用乘加残差判断真实方向，精确平局遵循偶数舍入。
            let scaled = time * 10.;
            let mut tenths = scaled.round_ties_even();
            if scaled.fract().abs() == 0.5 {
                let delta = time.mul_add(10., -scaled);
                if delta > 0. {
                    tenths = scaled.ceil();
                }
                if delta < 0. {
                    tenths = scaled.floor();
                }
            }
            // 保留 -0.0，与 Python 格式化去重键一致。
            if seen.insert((tenths.to_bits(), &**text)) {
                order.push(start + i);
            }
        }
    });
}

// 分离时间列与不可变文本引用，去重后不再让字符串占用排序和写回阶段的内存。
fn merge_ordered(
    py: Python<'_>,
    sources: &MergeInput<'_>,
    render: bool,
) -> Option<(Vec<f64>, Vec<usize>)> {
    let count: usize = sources.iter().map(|(items, _)| items.len()).sum();
    if count == 0 {
        return Some((Vec::new(), Vec::new()));
    }
    let mut times = Vec::with_capacity(count);
    let mut batches: Vec<Vec<PyBackedStr>> = (0..count.div_ceil(MERGE_BATCH))
        .map(|_| Vec::with_capacity(count.min(MERGE_BATCH)))
        .collect();
    let mut order = Vec::with_capacity(count);
    let t = PyString::new(py, "t");
    let m = PyString::new(py, "m");
    let extracted = (|| {
        let mut seen = HashSet::with_capacity(count);
        let mut slots = batches.iter_mut();
        let mut texts = slots.next()?;
        for (items, offset) in sources {
            for index in 0..items.len() {
                if texts.len() == MERGE_BATCH {
                    dedup_batch(py, &times, texts, &mut seen, &mut order);
                    texts = slots.next()?;
                }
                let item = items.get_item(index).ok()?;
                let d = item.cast::<PyDict>().ok()?;
                let raw = d.get_item(&t).ok()??;
                if render
                    && (!item.is_exact_instance_of::<PyDict>()
                        || !(raw.is_exact_instance_of::<PyFloat>()
                            || raw.is_exact_instance_of::<PyInt>()))
                {
                    return None;
                }
                let time = raw.extract::<f64>().ok()? + offset;
                if !time.is_finite() || time.abs() > 1e12 {
                    return None;
                }
                let text = d.get_item(&m).ok()??.extract::<PyBackedStr>().ok()?;
                times.push(time);
                texts.push(text);
            }
        }
        dedup_batch(py, &times, texts, &mut seen, &mut order);
        Some(())
    })();
    // 正常和回退路径都在持有 GIL 时分批释放，避免 PyO3 延迟到重新附着后集中析构。
    for batch in batches {
        if batch.len() == MERGE_BATCH {
            py.detach(std::thread::yield_now);
        }
    }
    extracted?;
    py.detach(|| order.sort_by(|&a, &b| times[a].partial_cmp(&times[b]).unwrap()));
    Some((times, order))
}

#[pyfunction]
fn merge_indices<'py>(py: Python<'py>, sources: MergeInput<'py>) -> Option<Bound<'py, PyList>> {
    let (_, order) = merge_ordered(py, &sources, false)?;
    let output = PyList::empty(py);
    for batch in order.chunks(MERGE_BATCH) {
        for &index in batch {
            output.append(index).ok()?;
        }
        if batch.len() == MERGE_BATCH {
            py.detach(std::thread::yield_now);
        }
    }
    Some(output)
}

// 直接生成保留行的浅拷贝，避免将几十万下标装箱并在 Python 侧展平来源和偏移。
#[pyfunction]
fn merge_rows<'py>(py: Python<'py>, sources: MergeInput<'py>) -> Option<Bound<'py, PyList>> {
    let mut count = 0;
    let ends: Vec<_> = sources
        .iter()
        .map(|(items, _)| {
            count += items.len();
            count
        })
        .collect();
    let (times, order) = merge_ordered(py, &sources, true)?;
    let t = PyString::new(py, "t");
    let p = PyString::new(py, "p");
    let mut stamps = vec![String::new(); order.len().min(MERGE_BATCH)];
    let output = PyList::empty(py);
    for batch in order.chunks(MERGE_BATCH) {
        // 仅格式化去重后的行，复用缓冲区；用实际的计算工作给事件循环留出调度窗口。
        py.detach(|| {
            for (&i, stamp) in batch.iter().zip(&mut stamps) {
                stamp.clear();
                write!(stamp, "{:.3}", times[i]).unwrap();
            }
        });
        for (&i, stamp) in batch.iter().zip(&mut stamps) {
            let source = ends.partition_point(|&end| end <= i);
            let start = if source == 0 { 0 } else { ends[source - 1] };
            let item = sources.get(source)?.0.get_item(i - start).ok()?;
            let comment = item.cast::<PyDict>().ok()?;
            let attr = comment.get_item(&p).ok()??;
            let attr = attr.cast_exact::<PyString>().ok()?.to_str().ok()?;
            if let Some(pos) = attr.find(',') {
                stamp.push_str(&attr[pos..]);
            }
            let row = comment.copy().ok()?;
            row.set_item(&t, times[i]).ok()?;
            row.set_item(&p, stamp.as_str()).ok()?;
            output.append(row).ok()?;
        }
    }
    Some(output)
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
    m.add_function(wrap_pyfunction!(merge_indices, m)?)?;
    m.add_function(wrap_pyfunction!(merge_rows, m)?)?;
    m.add_function(wrap_pyfunction!(playback_timing, m)?)?;
    Ok(())
}
