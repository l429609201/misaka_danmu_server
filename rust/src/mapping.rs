//! 分集缓存批处理：只处理常规 14 位分集号，其他格式交给 Python 原规则。
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyString};

#[pyfunction]
fn episode_mappings<'py>(
    py: Python<'py>,
    indices: &Bound<'py, PyDict>,
    template: &Bound<'py, PyDict>,
    prefix: &str,
    ttl: &Bound<'py, PyAny>,
) -> PyResult<Option<(u64, Bound<'py, PyDict>)>> {
    let entries = PyDict::new(py);
    let field = PyString::intern(py, "episode_index");
    let mut anime_id = None;
    for (key, index) in indices.iter() {
        // 自定义整数可能重载字符串格式；拒绝转换，以免改变缓存键。
        if !key.is_exact_instance_of::<PyInt>() {
            return Ok(None);
        }
        let id = key.extract::<u64>()?;
        if id / 1_000_000_000_000 != 25 {
            return Ok(None);
        }
        let current = id / 1_000_000 % 1_000_000;
        if anime_id.is_some_and(|previous| previous != current) {
            return Ok(None);
        }
        anime_id = Some(current);
        let row = template.copy()?;
        row.set_item(&field, index)?;
        entries.set_item(format!("{prefix}{id}"), (row, ttl))?;
    }
    Ok(anime_id.map(|id| (id, entries)))
}

/// 向可选扩展注册分集批处理接口。
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(episode_mappings, m)?)
}
