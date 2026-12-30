use crate::{danmaku, ProgressCounter};
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use pyo3::types::{PyBytes, PyDict, PyInt, PyList, PyString};

const XML_BATCH: usize = 8192;
type XmlRow = (PyBackedStr, PyBackedStr, Option<PyBackedStr>);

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

#[pyfunction(signature=(rows,episode,provider,server,tag,counter=None,*,compact=false))]
fn generate_xml(
    py: Python<'_>,
    rows: &Bound<'_, PyAny>,
    episode: u64,
    provider: &str,
    server: &str,
    tag: Option<&str>,
    counter: Option<&ProgressCounter>,
    compact: bool,
) -> PyResult<Option<String>> {
    if !compact {
        let rows: Vec<XmlRow> = rows.extract()?;
        return Ok(
            py.detach(|| danmaku::generate_counted(&rows, episode, provider, server, tag, counter))
        );
    }
    let rows = rows.cast::<PyList>()?;
    let total = rows.len();
    let Some(mut writer) = danmaku::XmlWriter::new(total, episode, provider, server, tag, counter)
    else {
        return Ok(None);
    };
    let p = PyString::new(py, "p");
    let m = PyString::new(py, "m");
    let cid = PyString::new(py, "cid");
    let empty = PyString::new(py, "").into_any();
    let mut batch = Vec::<XmlRow>::with_capacity(XML_BATCH.min(total));
    for start in (0..total).step_by(XML_BATCH) {
        // 每批只锁定不可变字符串，不在释放 GIL 后访问原始容器。
        for i in start..(start + XML_BATCH).min(total) {
            let Ok(item) = rows.get_item(i) else {
                return Ok(None);
            };
            let Ok(row) = item.cast_exact::<PyDict>() else {
                return Ok(None);
            };
            let Some(attr) = row.get_item(&p)? else {
                return Ok(None);
            };
            let attr: PyBackedStr = attr.extract()?;
            let text = row.get_item(&m)?;
            let id = row
                .get_item(&cid)?
                .filter(|v| !v.is_none())
                .map(|v| v.str()?.extract::<PyBackedStr>())
                .transpose()?;
            batch.push((attr, text.as_ref().unwrap_or(&empty).extract()?, id));
        }
        if py.detach(|| writer.append(&batch)).is_none() {
            return Ok(None);
        }
        batch.clear();
    }
    Ok((rows.len() == total).then(|| writer.finish()))
}

#[pyfunction(signature=(xml,*,compact=false))]
fn parse_xml<'py>(
    py: Python<'py>,
    xml: &str,
    compact: bool,
) -> PyResult<Option<Bound<'py, PyList>>> {
    let Some(mut reader) = py.detach(|| danmaku::XmlReader::new(xml)) else {
        return Ok(None);
    };
    let result = PyList::empty(py);
    let [p, m, t, cid] = ["p", "m", "t", "cid"].map(|key| PyString::new(py, key));
    let mut batch = Vec::new();
    while !reader.finished() {
        let valid = py.detach(|| {
            while batch.len() < XML_BATCH && !reader.finished() {
                batch.push(reader.next()?);
            }
            Some(())
        });
        if valid.is_none() {
            return Ok(None);
        }
        // 服务端直接构造最终字典；默认仍按扩展原有约定返回四元组列表。
        for row in batch.drain(..) {
            if compact {
                let dict = PyDict::new(py);
                dict.set_item(&p, row.0)?;
                dict.set_item(&m, row.1)?;
                dict.set_item(&t, row.2)?;
                dict.set_item(&cid, row.3)?;
                result.append(dict)?;
            } else {
                result.append(row)?;
            }
        }
    }
    Ok(Some(result))
}

#[pyfunction(signature=(xml,source,skip_admin,counter=None))]
fn parse_danmaku_xml(
    py: Python<'_>,
    xml: &str,
    source: String,
    skip_admin: bool,
    counter: Option<&ProgressCounter>,
) -> Option<Vec<crate::danmaku_xml::Row>> {
    py.detach(move || crate::danmaku_xml::parse_counted(xml, &source, skip_admin, counter))
}

#[pyfunction]
fn sample_indices(py: Python<'_>, attrs: Vec<String>, target: usize) -> Option<Vec<usize>> {
    py.detach(move || crate::playback::sample(&attrs, target))
}

#[pyfunction]
fn format_output(py: Python<'_>, attrs: Vec<PyBackedStr>) -> Option<Vec<String>> {
    py.detach(|| attrs.iter().map(|s| crate::playback::output(s)).collect())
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
    m.add("COMPACT_XML", true)?;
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
