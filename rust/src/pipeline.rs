//! 组合计算只跨一次 Python 边界，返回索引以保留原始附加字段。
use crate::{danmaku, plan::LastPlan, playback};
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use pyo3::types::{PyDict, PyList, PyString};
use regex::{Regex, RegexBuilder};
use std::sync::Arc;

fn compile(pattern: &str, texts: &[impl AsRef<str>]) -> Option<Arc<Regex>> {
    // Python 的 $ 还能匹配末尾换行之前；不能直接用 Rust 的严格末尾语义。
    if pattern.contains('$') && texts.iter().any(|text| text.as_ref().ends_with('\n')) {
        return None;
    }
    // 命中也须先检查当前批次的换行，不能缓存与文本相关的兼容性判断。
    static LAST: LastPlan<String, Regex> = LastPlan::new();
    LAST.get(pattern, pattern.len() <= 16 * 1024, || {
        RegexBuilder::new(pattern).size_limit(1 << 20).build().ok()
    })
}

#[pyfunction(signature=(texts,pattern,counter=None))]
fn filter_regex(
    py: Python<'_>,
    texts: Vec<String>,
    pattern: String,
    counter: Option<&crate::ProgressCounter>,
) -> Option<Vec<usize>> {
    py.detach(move || {
        let regex = compile(&pattern, &texts)?;
        Some(
            (0..texts.len())
                .filter(|&i| {
                    let keep = !regex.is_match(&texts[i]);
                    crate::tick(counter, i, texts.len());
                    keep
                })
                .collect(),
        )
    })
}

#[pyfunction]
fn playback_pipeline(
    py: Python<'_>,
    attrs: Vec<PyBackedStr>,
    texts: Vec<PyBackedStr>,
    limit: usize,
    words: Vec<String>,
    pattern: Option<String>,
) -> Option<Vec<(usize, String)>> {
    py.detach(|| {
        let sample = limit > 0 && limit < attrs.len();
        if !sample && pattern.is_none() && words.is_empty() {
            return attrs
                .iter()
                .enumerate()
                .map(|(i, p)| Some((i, danmaku::normalize(p, None, None)?)))
                .collect();
        }
        // 标准化不改变时间串。先按原始时间选行，再校验全批（包括被丢弃行）。
        let mut indices = if sample {
            playback::sample(&attrs, limit)?
        } else {
            (0..attrs.len()).collect()
        };
        // 采样后再过滤，不能把拦截掉的配额重新分配给其他弹幕。
        if pattern.is_some() || !words.is_empty() {
            if texts.len() != attrs.len() {
                return None;
            }
            if let Some(pattern) = &pattern {
                let regex = compile(pattern, &texts)?;
                indices.retain(|&i| !regex.is_match(&texts[i]));
            } else {
                playback::retain_literals(&mut indices, &texts, &words);
            }
        }
        // 输入借用不可变 Python 字符串，按采样后的位置直接写入输出。
        let mut slots = vec![usize::MAX; attrs.len()];
        let mut output = Vec::with_capacity(indices.len());
        for (pos, i) in indices.into_iter().enumerate() {
            slots[i] = pos;
            output.push((i, String::new()));
        }
        for (p, pos) in attrs.iter().zip(slots) {
            let fields = danmaku::fields(p, None, None)?;
            if pos != usize::MAX {
                output[pos].1 = fields.normalized();
            }
        }
        Some(output)
    })
}

const BATCH: usize = 4096;

// 直接读取服务端字典。先分片校验全部属性，再按全局采样顺序复制保留行。
#[pyfunction]
fn playback_rows<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyList>,
    limit: usize,
    words: Vec<String>,
    pattern: Option<String>,
) -> Option<Bound<'py, PyList>> {
    let total = items.len();
    let filtering = pattern.is_some() || !words.is_empty();
    let p = PyString::new(py, "p");
    let m = PyString::new(py, "m");
    let empty = PyString::new(py, "").into_any();
    let mut attrs = Vec::<PyBackedStr>::with_capacity(total);
    let mut texts = Vec::<PyBackedStr>::new();
    let mut canonical = Vec::with_capacity(total);
    for start in (0..total).step_by(BATCH) {
        for i in start..(start + BATCH).min(total) {
            let item = items.get_item(i).ok()?;
            let row = item.cast_exact::<PyDict>().ok()?;
            let attr = row.get_item(&p).ok()??;
            if !attr.is_exact_instance_of::<PyString>() {
                return None;
            }
            attrs.push(attr.extract().ok()?);
            if filtering {
                let text = row.get_item(&m).ok()?;
                texts.push(text.as_ref().unwrap_or(&empty).extract().ok()?);
            }
        }
        py.detach(|| {
            for attr in &attrs[start..] {
                canonical.push(danmaku::fields(attr, None, None)?.original.is_some());
            }
            Some(())
        })?;
    }
    let indices = py.detach(|| {
        let mut indices = if limit > 0 && limit < total {
            playback::sample(&attrs, limit)?
        } else {
            (0..total).collect()
        };
        if let Some(pattern) = pattern {
            let regex = compile(&pattern, &texts)?;
            indices.retain(|&i| !regex.is_match(&texts[i]));
        } else if filtering {
            playback::retain_literals(&mut indices, &texts, &words);
        }
        Some(indices)
    })?;
    let result = PyList::empty(py);
    for chunk in indices.chunks(BATCH) {
        // 规范九段直接保留不可变字符串，不创建 Python 索引和元组。
        let replacements = py.detach(|| {
            chunk
                .iter()
                .map(|&i| {
                    if canonical[i] {
                        Some(None)
                    } else {
                        Some(Some(danmaku::normalize(&attrs[i], None, None)?))
                    }
                })
                .collect::<Option<Vec<_>>>()
        })?;
        for (&i, replacement) in chunk.iter().zip(replacements) {
            let item = items.get_item(i).ok()?;
            let row = item.cast_exact::<PyDict>().ok()?.copy().ok()?;
            if let Some(value) = replacement {
                row.set_item(&p, value).ok()?;
            }
            result.append(row).ok()?;
        }
    }
    (items.len() == total).then_some(result)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(playback_rows, m)?)?;
    m.add_function(wrap_pyfunction!(filter_regex, m)?)?;
    m.add_function(wrap_pyfunction!(playback_pipeline, m)?)
}
