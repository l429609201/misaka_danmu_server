//! 格式工具不依赖网站名称。保留对象顺序，不支持的数值交还参考解码器。
use crate::ProgressCounter;
use brotli::{BrotliDecompressStream, BrotliResult, BrotliState, HeapAlloc};
use flate2::read::{DeflateDecoder, MultiGzDecoder, ZlibDecoder};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};
use serde_json::Value;
use std::io::Read;

pub(crate) fn to_python(py: Python<'_>, value: Value) -> PyResult<Py<PyAny>> {
    match value {
        Value::Null => Ok(py.None()),
        Value::Bool(v) => Ok(v.into_pyobject(py)?.to_owned().into_any().unbind()),
        Value::String(v) => Ok(v.into_pyobject(py)?.into_any().unbind()),
        Value::Number(v) => {
            if let Some(i) = v.as_i64() {
                return Ok(i.into_pyobject(py)?.into_any().unbind());
            }
            if let Some(i) = v.as_u64() {
                return Ok(i.into_pyobject(py)?.into_any().unbind());
            }
            Ok(v.as_f64().unwrap().into_pyobject(py)?.into_any().unbind())
        }
        Value::Array(values) => {
            let arr = PyList::empty(py);
            for v in values {
                arr.append(to_python(py, v)?)?;
            }
            Ok(arr.into_any().unbind())
        }
        Value::Object(values) => {
            let obj = PyDict::new(py);
            for (k, v) in values {
                obj.set_item(k, to_python(py, v)?)?;
            }
            Ok(obj.into_any().unbind())
        }
    }
}

// 复用已有的兼容性扫描，不为计数单独遍历输入。
pub(crate) fn checked_json(data: &[u8], counter: Option<&ProgressCounter>) -> Option<Value> {
    // serde_json 对超出 u64 的整数可能转成浮点；保守回退，避免破坏长 ID。
    let mut digits = 0;
    let mut quoted = false;
    let mut escaped = false;
    for (index, &c) in data.iter().enumerate() {
        if index & 65535 == 0 {
            if let Some(c) = counter {
                c.report(index, data.len());
            }
        }
        if escaped {
            escaped = false;
            continue;
        }
        if quoted && c == b'\\' {
            escaped = true;
            continue;
        }
        if c == b'"' {
            quoted = !quoted;
        }
        if quoted {
            continue;
        }
        // JSON 的整数 -0 在 Python 中是 int，而 serde 可能转成 -0.0。
        if c == b'-' && data.get(index + 1) == Some(&b'0') {
            return None;
        }
        if c.is_ascii_digit() {
            digits += 1;
            if digits > 18 {
                return None;
            }
        } else {
            digits = 0;
        }
    }
    if let Some(c) = counter {
        c.report(data.len(), data.len());
    }
    serde_json::from_slice(data).ok()
}
#[pyfunction(signature=(data,path,counter=None))]
fn decode_json(
    py: Python<'_>,
    data: &[u8],
    path: Vec<String>,
    counter: Option<&ProgressCounter>,
) -> PyResult<Option<(Py<PyAny>,)>> {
    let value = py.detach(|| {
        let mut root = checked_json(data, counter)?;
        for part in path {
            root = match root {
                Value::Object(mut map) => map.swap_remove(&part).unwrap_or(Value::Null),
                _ => Value::Null,
            };
        }
        Some(root)
    });
    // 单元素元组区分合法 JSON null 与回退信号。
    value.map(|v| to_python(py, v).map(|o| (o,))).transpose()
}

// Read 包装会吞掉末尾的额外数据；流式接口可检查完整消费并限制输出。
fn decode_brotli(data: &[u8], limit: usize, counter: Option<&ProgressCounter>) -> Option<Vec<u8>> {
    let mut state = BrotliState::new(
        HeapAlloc::default(),
        HeapAlloc::default(),
        HeapAlloc::default(),
    );
    let (mut remaining, mut offset, mut total) = (data.len(), 0, 0);
    let mut out = Vec::new();
    let mut buffer = [0; 16384];
    loop {
        let mut available = buffer.len();
        let mut written = 0;
        let status = BrotliDecompressStream(
            &mut remaining,
            &mut offset,
            data,
            &mut available,
            &mut written,
            &mut buffer,
            &mut total,
            &mut state,
        );
        if out.len() + written > limit {
            return None;
        }
        out.extend_from_slice(&buffer[..written]);
        if let Some(c) = counter {
            c.report(offset, data.len());
        }
        match status {
            BrotliResult::ResultSuccess if remaining == 0 => return Some(out),
            BrotliResult::NeedsMoreOutput if written > 0 => continue,
            _ => return None,
        }
    }
}

// 记录压缩输入的读取量；解码器预读完毕仍需等待完整性校验成功。
struct Metered<'a> {
    data: &'a [u8],
    total: usize,
    counter: &'a ProgressCounter,
}
impl Read for Metered<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = self.data.read(buf)?;
        self.counter
            .report(self.total - self.data.len(), self.total);
        Ok(n)
    }
}
fn decoder<'a, R: Read + 'a>(reader: R, codec: &str) -> Option<Box<dyn Read + 'a>> {
    Some(match codec {
        "zlib" => Box::new(ZlibDecoder::new(reader)),
        "deflate" => Box::new(DeflateDecoder::new(reader)),
        "gzip" => Box::new(MultiGzDecoder::new(reader)),
        _ => return None,
    })
}
#[pyfunction(signature=(data,codec,limit,counter=None))]
fn decompress<'py>(
    py: Python<'py>,
    data: &[u8],
    codec: &str,
    limit: usize,
    counter: Option<&ProgressCounter>,
) -> Option<Bound<'py, PyBytes>> {
    let bytes = py.detach(|| {
        if codec == "brotli" {
            return decode_brotli(data, limit, counter);
        }
        let reader = match counter {
            None => decoder(data, codec)?,
            Some(c) => decoder(
                Metered {
                    data,
                    total: data.len(),
                    counter: c,
                },
                codec,
            )?,
        };
        let mut out = Vec::new();
        reader
            .take(limit.checked_add(1)? as u64)
            .read_to_end(&mut out)
            .ok()?;
        (out.len() <= limit).then_some(out)
    })?;
    Some(PyBytes::new(py, &bytes))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(decode_json, m)?)?;
    m.add_function(wrap_pyfunction!(decompress, m)?)
}
