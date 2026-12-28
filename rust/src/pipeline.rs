//! 组合计算只跨一次 Python 边界，返回索引以保留原始附加字段。
use crate::{danmaku, playback};
use pyo3::prelude::*;
use regex::{Regex, RegexBuilder};

fn compile(pattern: &str, texts: &[String]) -> Option<Regex> {
    // Python 的 $ 还能匹配末尾换行之前；不能直接用 Rust 的严格末尾语义。
    if pattern.contains('$') && texts.iter().any(|text| text.ends_with('\n')) {
        return None;
    }
    RegexBuilder::new(pattern).size_limit(1 << 20).build().ok()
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
    attrs: Vec<String>,
    texts: Vec<String>,
    limit: usize,
    words: Vec<String>,
    pattern: Option<String>,
) -> Option<Vec<(usize, String)>> {
    py.detach(move || {
        let mut normalized = attrs
            .iter()
            .map(|p| danmaku::normalize(p, None, None))
            .collect::<Option<Vec<_>>>()?;
        let mut indices = if limit > 0 && limit < attrs.len() {
            playback::sample(&normalized, limit)?
        } else {
            (0..attrs.len()).collect()
        };
        // 采样后再过滤，不能把拦截掉的配额重新分配给其他弹幕。
        if pattern.is_some() || !words.is_empty() {
            if texts.len() != attrs.len() {
                return None;
            }
            if let Some(pattern) = pattern {
                let regex = compile(&pattern, &texts)?;
                indices.retain(|&i| !regex.is_match(&texts[i]));
            } else {
                playback::retain_literals(&mut indices, &texts, &words);
            }
        }
        Some(
            indices
                .into_iter()
                .map(|i| (i, std::mem::take(&mut normalized[i])))
                .collect(),
        )
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(filter_regex, m)?)?;
    m.add_function(wrap_pyfunction!(playback_pipeline, m)?)
}
