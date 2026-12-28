//! JSON 对象数组：并行解析独立分片，再按原序统一去重、合并同文。
use pyo3::prelude::*;
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::thread;

type Output = (String, String, String, f64);
struct Schema {
    source: String,
    fields: [String; 6],
    scale: u32,
    modes: HashMap<i64, u32>,
    sizes: HashMap<i64, u32>,
    suffix: String,
}

struct Row {
    numeric_id: bool,
    id: String,
    text: String,
    time: i64,
    attrs: String,
}

fn integer(value: &Value) -> Option<i64> {
    value.as_i64().or_else(|| value.as_str()?.parse().ok())
}

fn parse_chunk(bytes: &[u8], schema: &Schema) -> Option<Vec<Row>> {
    // 每片独立验证为完整数组；若切中字符串或嵌套对象，解析失败则整包回退。
    let mut buf = Vec::with_capacity(bytes.len() + 2);
    buf.push(b'[');
    buf.extend_from_slice(bytes);
    buf.push(b']');
    let items = serde_json::from_slice::<Vec<Value>>(&buf).ok()?;
    if items.is_empty() {
        return None;
    }
    let [id, text, time, mode, color, size] = &schema.fields;
    items
        .into_iter()
        .map(|mut item| {
            let obj = item.as_object_mut()?;
            let (numeric_id, id) = match obj.get_mut(id)? {
                Value::String(s) if !s.is_empty() => (false, std::mem::take(s)),
                v => (true, v.as_i64().filter(|&i| i != 0)?.to_string()),
            };
            let Value::String(text) = obj.get_mut(text)?.take() else {
                return None;
            };
            let raw_time = obj.get(time);
            let time = raw_time.map_or(Some(0), integer)?;
            // 仅接受可精确表示为百分之一秒整数倍的常规时间，避免改变 Python 舍入。
            if time.unsigned_abs() > 1_000_000_000
                || time == 0
                    && raw_time
                        .and_then(Value::as_str)
                        .is_some_and(|s| s.starts_with('-'))
            {
                return None;
            }
            let pos = obj.get(mode).map_or(Some(0), integer)?;
            let mode = schema.modes.get(&pos).copied().unwrap_or(1);
            let size = obj
                .get(size)
                .and_then(Value::as_i64)
                .and_then(|v| schema.sizes.get(&v))
                .copied()
                .unwrap_or(24);
            let color = match obj.get(color) {
                None => 0xffffff,
                Some(v) => u32::from_str_radix(v.as_str()?.trim_start_matches('#'), 16).ok()?,
            };
            let seconds = time as f64 / schema.scale as f64;
            let attrs = format!(
                "{seconds:.2},{mode},{size},{color},0,0,[{}],{id},0",
                schema.source
            );
            Some(Row {
                numeric_id,
                id,
                text,
                time,
                attrs,
            })
        })
        .collect()
}

fn boundary(data: &[u8], from: usize) -> Option<usize> {
    // 仅在目标位置附近找候选边界，不再串行扫描整包。实际合法性由 JSON 解码器验证。
    let offset = data.get(from..)?.iter().position(|&b| b == b'}')? + from;
    let comma = offset
        + 1
        + data[offset + 1..]
            .iter()
            .position(|b| !b.is_ascii_whitespace())?;
    (data[comma] == b',').then_some(comma)
}

fn convert(data: &[u8], schema: &Schema, parallel: bool) -> Option<(usize, Vec<Output>)> {
    // JSON 不允许垂直制表符等其他 ASCII 空白。
    let non_space = |b: &u8| !matches!(b, b' ' | b'\n' | b'\r' | b'\t');
    let start = data.iter().position(non_space)?;
    let end = data.iter().rposition(non_space)?;
    let [b'[', body @ .., b']'] = &data[start..=end] else {
        return None;
    };
    if schema.scale == 0 || 100 % schema.scale != 0 {
        return None;
    }
    // XML 与 JSON 共享进程预算；忙时直接交还原解析路径，不排队或额外建线程。
    let chunks = if parallel {
        if thread::available_parallelism().ok()?.get() < 3 {
            return None;
        }
        let _slot = crate::danmaku_xml::PARALLEL_SLOT.try_lock().ok()?;
        let a = boundary(body, body.len() / 3)?;
        let b = boundary(body, 2 * body.len() / 3)?;
        if a >= b {
            return None;
        }
        // 复用调用线程负责末片，每次调用最多新增两个有作用域的工作线程。
        thread::scope(|scope| {
            let first = thread::Builder::new()
                .spawn_scoped(scope, || parse_chunk(&body[..a], schema))
                .ok()?;
            let second = thread::Builder::new()
                .spawn_scoped(scope, || parse_chunk(&body[a + 1..b], schema))
                .ok()?;
            let third = parse_chunk(&body[b + 1..], schema);
            Some(vec![first.join().ok()??, second.join().ok()??, third?])
        })?
    } else {
        vec![parse_chunk(body, schema)?]
    };
    let count = chunks.iter().map(Vec::len).sum();
    let mut seen = HashSet::with_capacity(count);
    let mut indices = HashMap::with_capacity(count);
    let mut groups: Vec<(&Row, usize)> = Vec::with_capacity(count);
    for row in chunks.iter().flatten() {
        // 数字和字符串 ID 是两个不同的键；内容首次出现的位置决定输出顺序。
        if !seen.insert((row.numeric_id, &row.id)) {
            continue;
        }
        let index = *indices.entry(&row.text).or_insert_with(|| {
            groups.push((row, 0));
            groups.len() - 1
        });
        let (first, n) = &mut groups[index];
        *n += 1;
        if row.time < first.time {
            *first = row;
        }
    }
    let rows = groups
        .into_iter()
        .map(|(row, n)| {
            let text = if n > 1 {
                format!("{}{}{n}", row.text, schema.suffix)
            } else {
                row.text.clone()
            };
            (
                row.id.clone(),
                row.attrs.clone(),
                text,
                row.time as f64 / schema.scale as f64,
            )
        })
        .collect();
    Some((count, rows))
}

#[pyfunction(signature=(data, source, fields, time_scale, modes, sizes, suffix, parallel=true))]
#[allow(clippy::too_many_arguments)]
fn convert_grouped(
    py: Python<'_>,
    data: &[u8],
    source: String,
    fields: [String; 6],
    time_scale: u32,
    modes: HashMap<i64, u32>,
    sizes: HashMap<i64, u32>,
    suffix: String,
    parallel: bool,
) -> Option<(usize, Vec<Output>)> {
    let schema = Schema {
        source,
        fields,
        scale: time_scale,
        modes,
        sizes,
        suffix,
    };
    py.detach(move || convert(data, &schema, parallel))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(convert_grouped, m)?)
}
