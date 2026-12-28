use crate::{danmaku, ProgressCounter};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyInt};

#[pyfunction(signature=(attrs,counter=None))]
fn normalize_batch(
    py: Python<'_>,
    attrs: Vec<String>,
    counter: Option<&ProgressCounter>,
) -> Option<Vec<String>> {
    py.detach(move || {
        attrs
            .iter()
            .enumerate()
            .map(|(i, p)| {
                let v = danmaku::normalize(p, None, None);
                crate::tick(counter, i, attrs.len());
                v
            })
            .collect()
    })
}

#[pyfunction(signature=(rows,episode,provider,server,tag,counter=None))]
fn generate_xml(
    py: Python<'_>,
    rows: Vec<danmaku::Input>,
    episode: u64,
    provider: String,
    server: String,
    tag: Option<String>,
    counter: Option<&ProgressCounter>,
) -> Option<String> {
    py.detach(move || {
        danmaku::generate_counted(&rows, episode, &provider, &server, tag.as_deref(), counter)
    })
}

#[pyfunction]
fn parse_xml(py: Python<'_>, xml: String) -> Option<Vec<danmaku::Output>> {
    py.detach(move || danmaku::parse(&xml))
}

#[pyfunction(signature=(xml,source,skip_admin,counter=None))]
fn parse_danmaku_xml(
    py: Python<'_>,
    xml: String,
    source: String,
    skip_admin: bool,
    counter: Option<&ProgressCounter>,
) -> Option<Vec<crate::danmaku_xml::Row>> {
    py.detach(move || crate::danmaku_xml::parse_counted(&xml, &source, skip_admin, counter))
}

#[pyfunction]
fn sample_indices(py: Python<'_>, attrs: Vec<String>, target: usize) -> Option<Vec<usize>> {
    py.detach(move || crate::playback::sample(&attrs, target))
}

#[pyfunction]
fn format_output(py: Python<'_>, attrs: Vec<String>) -> Option<Vec<String>> {
    py.detach(move || attrs.iter().map(|s| crate::playback::output(s)).collect())
}

#[pyfunction]
fn repeat_indices(py: Python<'_>, texts: Vec<String>, threshold: u64) -> Option<Vec<usize>> {
    py.detach(move || crate::playback::repeats(&texts, threshold))
}

#[pyfunction(signature=(texts,words,counter=None))]
fn filter_literals(
    py: Python<'_>,
    texts: Vec<String>,
    words: Vec<String>,
    counter: Option<&ProgressCounter>,
) -> Vec<usize> {
    py.detach(move || {
        let mut indices = (0..texts.len()).collect();
        crate::playback::retain_counted(&mut indices, &texts, &words, counter);
        indices
    })
}

#[pyfunction]
fn candidate_masks(
    py: Python<'_>,
    titles: Vec<String>,
    aliases: Vec<String>,
) -> PyResult<Py<PyAny>> {
    use crate::search::Masks;
    match py.detach(move || crate::search::masks(&titles, &aliases)) {
        Masks::Short(rows) => Ok(rows.into_pyobject(py)?.into_any().unbind()),
        Masks::Wide(rows) => {
            // 通过稳定 ABI 构造任意精度整数，不把分块格式暴露给业务层。
            let convert = py.get_type::<PyInt>().getattr("from_bytes")?;
            let number = |bytes: Vec<u8>| convert.call1((PyBytes::new(py, &bytes), "little"));
            let pairs = rows
                .into_iter()
                .map(|(a, b)| Ok((number(a)?, number(b)?)))
                .collect::<PyResult<Vec<_>>>()?;
            Ok(pairs.into_pyobject(py)?.into_any().unbind())
        }
    }
}

#[pyfunction(signature=(rows,dedup,counter=None))]
fn merge_order(
    py: Python<'_>,
    rows: Vec<(f64, String)>,
    dedup: bool,
    counter: Option<&ProgressCounter>,
) -> Option<Vec<usize>> {
    py.detach(move || crate::edit::order_counted(&rows, dedup, counter))
}

#[pyfunction]
fn adjust_times(
    py: Python<'_>,
    times: Vec<f64>,
    offset: f64,
    clamp: bool,
    scale: Option<(f64, f64)>,
) -> Option<Vec<f64>> {
    py.detach(move || crate::edit::timing(&times, offset, clamp, scale))
}

#[pymodule]
fn misaka_danmu_rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    m.add_class::<ProgressCounter>()?;
    crate::filenames::register(m)?;
    crate::fusion::register(m)?;
    crate::grouped::register(m)?;
    crate::mapping::register(m)?;
    crate::matching::register(m)?;
    crate::pipeline::register(m)?;
    crate::payload::register(m)?;
    crate::extraction::register(m)?;
    m.add("PAYLOAD_PROGRESS", true)?;
    m.add_function(wrap_pyfunction!(candidate_masks, m)?)?;
    m.add_function(wrap_pyfunction!(merge_order, m)?)?;
    m.add_function(wrap_pyfunction!(adjust_times, m)?)?;
    m.add("VERSION", env!("CARGO_PKG_VERSION"))?;
    m.add_function(wrap_pyfunction!(normalize_batch, m)?)?;
    m.add_function(wrap_pyfunction!(generate_xml, m)?)?;
    m.add_function(wrap_pyfunction!(parse_xml, m)?)?;
    m.add_function(wrap_pyfunction!(parse_danmaku_xml, m)?)?;
    m.add_function(wrap_pyfunction!(sample_indices, m)?)?;
    m.add_function(wrap_pyfunction!(format_output, m)?)?;
    m.add_function(wrap_pyfunction!(repeat_indices, m)?)?;
    m.add_function(wrap_pyfunction!(filter_literals, m)?)?;
    Ok(())
}
