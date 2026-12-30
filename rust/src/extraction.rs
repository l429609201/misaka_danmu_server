//! 声明式批处理只输出所需字段；无法保证与参考实现一致时整批回退。
use crate::{
    payload::{checked_json, to_python},
    plan::LastPlan,
    tick, ProgressCounter,
};
use prost_reflect::{
    DescriptorPool, DynamicMessage, FieldDescriptor, MessageDescriptor, ReflectMessage,
    Value as Proto,
};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString};
use scraper::{Html, Selector};
use serde_json::{Map, Value};
use std::borrow::Cow;
use std::sync::Arc;

// 只保留最近一套小型描述；完整字节匹配确保同名协议更新后不会复用旧定义。
fn descriptor_pool(bytes: &[u8]) -> Option<Arc<DescriptorPool>> {
    static LAST: LastPlan<Vec<u8>, DescriptorPool> = LastPlan::new();
    LAST.get(bytes, bytes.len() <= 64 * 1024, || {
        DescriptorPool::decode(bytes).ok()
    })
}

const MAX: usize = 500_000;
type Fields = Vec<(String, String)>;
fn specs(fields: &str) -> Option<Arc<Fields>> {
    // 此处仅解析通用字符串映射，根路径、格式校验和协议绑定仍属于本次请求。
    static LAST: LastPlan<String, Fields> = LastPlan::new();
    LAST.get(fields, fields.len() <= 8192, || {
        serde_json::from_str::<Value>(fields)
            .ok()?
            .as_object()?
            .iter()
            .map(|(k, v)| Some((k.clone(), v.as_str()?.to_owned())))
            .collect()
    })
}
type Counter<'a> = Option<&'a ProgressCounter>;
fn parts(path: &str) -> Vec<&str> {
    if path.is_empty() {
        Vec::new()
    } else {
        path.split('.').collect()
    }
}
fn get<'a>(mut value: &'a Value, path: &[&str]) -> &'a Value {
    for &k in path {
        value = &value[k];
    }
    value
}
fn project(root: &Value, path: &str, fields: &Fields, c: Counter) -> Option<Vec<Value>> {
    let rows = get(root, &parts(path)).as_array()?;
    if rows.len() > MAX {
        return None;
    }
    let paths: Vec<_> = fields.iter().map(|(k, v)| (k, parts(v))).collect();
    let mut out = Vec::with_capacity(rows.len());
    for (i, row) in rows.iter().enumerate() {
        let mut obj = Map::with_capacity(fields.len());
        for (key, spec) in &paths {
            obj.insert((*key).clone(), get(row, spec).clone());
        }
        out.push(Value::Object(obj));
        tick(c, i, rows.len());
    }
    Some(out)
}
// 同一 repeated 字段内的消息类型相同，按当前批的真实描述解析一次，不跨协议复用字段号。
enum ProtoStep {
    Field(FieldDescriptor),
    Missing,
    Unsupported,
}
fn proto_path(mut desc: MessageDescriptor, mut spec: &str) -> Vec<ProtoStep> {
    let mut path = Vec::new();
    loop {
        if desc.full_name().starts_with("google.protobuf.")
            && matches!(
                desc.name(),
                "Any" | "Timestamp" | "Duration" | "Struct" | "ListValue" | "Value" | "FieldMask"
            )
        {
            path.push(ProtoStep::Unsupported);
            break;
        }
        let (name, rest) = spec.split_once('.').unwrap_or((spec, ""));
        let Some(field) = desc.get_field_by_name(name) else {
            path.push(ProtoStep::Missing);
            break;
        };
        let kind = field.kind();
        path.push(ProtoStep::Field(field));
        if name == spec {
            break;
        }
        // 只有父字段存在时才触发不兼容回退。
        let Some(child) = kind.as_message().filter(|_| !rest.is_empty()) else {
            path.push(ProtoStep::Unsupported);
            break;
        };
        desc = child.clone();
        spec = rest;
    }
    path
}
fn proto_field(msg: &DynamicMessage, path: &[ProtoStep]) -> Option<Value> {
    let (field, rest) = path.split_first()?;
    let field = match field {
        ProtoStep::Missing => return Some(Value::Null),
        ProtoStep::Unsupported => return None,
        ProtoStep::Field(field) => field,
    };
    if !msg.has_field(field) {
        return Some(Value::Null);
    }
    let v = msg.get_field(field);
    if !rest.is_empty() {
        return proto_field(v.as_message()?, rest);
    }
    Some(match v.as_ref() {
        Proto::String(x) => Value::from(x.as_str()),
        Proto::Bool(x) => Value::from(*x),
        Proto::I32(x) => Value::from(*x),
        Proto::U32(x) => Value::from(*x),
        Proto::I64(x) => Value::from(x.to_string()),
        Proto::U64(x) => Value::from(x.to_string()),
        _ => return None,
    })
}
fn protobuf(
    mut msg: DynamicMessage,
    path: &str,
    fields: &Fields,
    c: Counter,
) -> Option<Vec<Value>> {
    let mut parts = path.split('.').peekable();
    while let Some(part) = parts.next() {
        if !msg.has_field_by_name(part) {
            return None;
        }
        match msg.take_field_by_name(part)? {
            Proto::Message(child) => msg = child,
            Proto::List(rows) if parts.peek().is_none() && rows.len() <= MAX => {
                let total = rows.len();
                if total == 0 {
                    return Some(Vec::new());
                }
                let desc = rows.first()?.as_message()?.descriptor();
                let paths: Vec<_> = fields
                    .iter()
                    .map(|(key, spec)| (key, proto_path(desc.clone(), spec)))
                    .collect();
                let mut out = Vec::with_capacity(total);
                for (i, row) in rows.into_iter().enumerate() {
                    let mut obj = Map::with_capacity(fields.len());
                    let item = row.as_message()?;
                    for (key, spec) in &paths {
                        obj.insert((*key).clone(), proto_field(item, spec)?);
                    }
                    out.push(Value::Object(obj));
                    tick(c, i, total);
                }
                return Some(out);
            }
            _ => return None,
        }
    }
    None
}
type Conversion = (String, bool, usize, bool);
enum Output {
    Rows(Vec<Value>),
    Comments(Vec<(String, String)>),
}

fn xml(
    text: &str,
    path: &str,
    fields: &Fields,
    c: Counter,
    conversion: Option<&Conversion>,
) -> Option<Output> {
    if text.contains("<!")
        || text.contains("xmlns")
        || path.contains("..")
        || path.contains(['[', '*', '@'])
    {
        return None;
    }
    let doc = roxmltree::Document::parse(text).ok()?;
    let root = doc.root_element();
    let path = path.trim_start_matches('/');
    let path = path
        .strip_prefix(&format!("{}/", root.tag_name().name()))
        .unwrap_or(path);
    let mut nodes = vec![root];
    for name in path.split('/') {
        if name == "."
            || name.is_empty()
            || !name
                .chars()
                .all(|v| v.is_alphanumeric() || "_.-".contains(v))
        {
            return None;
        }
        nodes = nodes
            .iter()
            .flat_map(|node| node.children())
            .filter(|n| n.has_tag_name(name))
            .take(MAX + 1)
            .collect();
        if nodes.len() > MAX {
            return None;
        }
    }
    // 字段语法与具体节点无关，仅需校验一次。
    if !nodes.is_empty()
        && fields.iter().any(|(_, spec)| {
            !spec.starts_with('@')
                && !spec
                    .chars()
                    .all(|v| v.is_alphanumeric() || "_-".contains(v))
        })
    {
        return None;
    }
    let rows = nodes.iter().enumerate().map(|(i, node)| {
        let mut obj = Map::with_capacity(fields.len());
        for (key, spec) in fields {
            let val = if let Some(attr) = spec.strip_prefix('@') {
                node.attribute(attr)
            } else {
                node.children()
                    .find(|n| n.has_tag_name(spec.as_str()))
                    .map(|v| v.text().unwrap_or(""))
            };
            obj.insert(key.clone(), Value::from(val));
        }
        if conversion.is_none() {
            tick(c, i, nodes.len());
        }
        Value::Object(obj)
    });
    // 融合转换逐行消费投影，避免同时持有整批字段字典和输出。
    match conversion {
        Some((source, ms, prec, sort)) if *prec <= 9 => {
            convert(rows, None, source, *ms, *prec, *sort, c).map(Output::Comments)
        }
        None => Some(Output::Rows(rows.collect())),
        _ => None,
    }
}
fn parse_selector(s: &str) -> Option<Selector> {
    if s.len() > 256
        || !s
            .chars()
            .all(|v| v.is_ascii_alphanumeric() || "-_ .#>".contains(v))
    {
        return None;
    }
    Selector::parse(s).ok()
}

type HtmlFields = Vec<(String, Option<Selector>, Option<String>)>;
fn html_fields(fields: &str) -> Option<Arc<HtmlFields>> {
    static LAST: LastPlan<String, HtmlFields> = LastPlan::new();
    LAST.get(fields, fields.len() <= 8192, || {
        let fields: Value = serde_json::from_str(fields).ok()?;
        let mut specs = Vec::new();
        for (key, spec) in fields.as_object()? {
            let child = match spec.get("selector") {
                Some(v) if !v.as_str()?.is_empty() => Some(parse_selector(v.as_str()?)?),
                _ => None,
            };
            let attr = match spec.get("attr") {
                None => None,
                Some(v) => {
                    let a = v.as_str()?;
                    if !matches!(a, "id" | "href" | "src" | "title" | "value" | "alt")
                        && !a.starts_with("data-")
                    {
                        return None;
                    }
                    Some(a.to_owned())
                }
            };
            specs.push((key.clone(), child, attr));
        }
        Some(specs)
    })
}

fn html(
    text: &str,
    selector: &str,
    fields: &str,
    c: Counter,
    embedded: bool,
    path: &str,
) -> Option<Vec<Value>> {
    // 不用另一套解析器猜测畸形文档、复杂选择器或多值属性的兼容语义。
    if text.contains('\0') || text.contains("<table") || text.contains("<template") {
        return None;
    }
    static LAST: LastPlan<String, Selector> = LastPlan::new();
    let sel = LAST.get(selector, selector.len() <= 256, || parse_selector(selector))?;
    let doc = Html::parse_document(text);
    let nodes: Vec<_> = doc
        .select(&sel)
        .take(if embedded { 1 } else { MAX + 1 })
        .collect();
    if nodes.len() > MAX {
        return None;
    }
    if embedded {
        let node = nodes.first()?;
        if node.value().name() != "script" {
            return None;
        }
        let json = checked_json(node.inner_html().as_bytes(), None)?;
        return project(&json, path, specs(fields)?.as_ref(), c);
    }
    let specs = html_fields(fields)?;
    let mut out = Vec::with_capacity(nodes.len());
    for (i, node) in nodes.iter().enumerate() {
        let mut obj = Map::with_capacity(specs.len());
        for (key, child, attr) in specs.iter() {
            let target = match child {
                Some(s) => node.select(s).next(),
                None => Some(*node),
            };
            let v = match (target, attr) {
                (None, _) => Value::Null,
                (Some(n), Some(a)) => Value::from(n.attr(a)),
                (Some(n), None) => {
                    if n.descendants().any(|d| {
                        d.value()
                            .as_element()
                            .is_some_and(|e| matches!(e.name(), "script" | "style"))
                    }) {
                        return None;
                    }
                    Value::String(n.text().map(str::trim).collect())
                }
            };
            obj.insert(key.clone(), v);
        }
        out.push(Value::Object(obj));
        tick(c, i, nodes.len());
    }
    Some(out)
}
fn scalar(v: &Value) -> Option<Cow<'_, str>> {
    match v {
        Value::String(s) => Some(Cow::Borrowed(s)),
        Value::Number(n) => Some(Cow::Owned(n.to_string())),
        _ => None,
    }
}
fn integer(v: &Value, default: i64) -> Option<i64> {
    if v.is_null() {
        Some(default)
    } else {
        scalar(v)?.trim().parse().ok()
    }
}
// JSON 直接按映射读取每一行，不保留第二份记录树。
fn convert<T: std::borrow::Borrow<Value>>(
    rows: impl ExactSizeIterator<Item = T>,
    fields: Option<&Fields>,
    source: &str,
    ms: bool,
    precision: usize,
    sort: bool,
    c: Counter,
) -> Option<Vec<(String, String)>> {
    let total = rows.len();
    if total > MAX {
        return None;
    }
    let mut result = Vec::with_capacity(total);
    // 批量转换前只拆一次路径，行内不重复分词。
    let path = |key: &'static str| match fields {
        None => Some(vec![key]),
        Some(f) => f.iter().find(|(k, _)| k == key).map(|(_, v)| parts(v)),
    };
    let (text_path, time_path, id_path, mode_path, size_path, color_path) = (
        path("text")?,
        path("time")?,
        path("id"),
        path("mode"),
        path("size"),
        path("color"),
    );
    for (i, row) in rows.enumerate() {
        let row = row.borrow();
        let field =
            |spec: &Option<Vec<&str>>| spec.as_deref().map_or(&Value::Null, |key| get(row, key));
        let text = get(row, &text_path);
        let stamp_value = get(row, &time_path);
        if stamp_value.is_null() || text.is_null() {
            tick(c, i, total);
            continue;
        }
        let text = text.as_str()?;
        if text.is_empty() {
            tick(c, i, total);
            continue;
        }
        let id_value = field(&id_path);
        let t = scalar(stamp_value)?.trim().parse::<f64>().ok()? / if ms { 1000. } else { 1. };
        if !t.is_finite() || t.abs() > 1e9 {
            return None;
        }
        let mut stamp = format!("{t:.precision$}");
        if stamp.contains('.') {
            while stamp.ends_with('0') {
                stamp.pop();
            }
            if stamp.ends_with('.') {
                stamp.push('0');
            }
        } else {
            stamp.push_str(".0");
        }
        let time = stamp.parse::<f64>().ok()?;
        if time != 0. && time.abs() < 0.0001 {
            return None;
        }
        let mode = integer(field(&mode_path), 1)?;
        let size = integer(field(&size_path), 25)?;
        let color = integer(field(&color_path), 16777215)?;
        if !(1..=9).contains(&mode) || size < 1 || !(0..=16777215).contains(&color) {
            return None;
        }
        let id = if id_value.is_null() {
            Cow::Borrowed("0")
        } else {
            scalar(id_value)?
        };
        let id = id.trim();
        if id.is_empty() || id.contains([',', '\r', '\n']) || id_value.is_f64() {
            return None;
        }
        result.push((
            time,
            (
                format!("{stamp},{mode},{size},{color},0,0,[{source}],{id},0"),
                text.to_string(),
            ),
        ));
        tick(c, i, total);
    }
    if sort {
        result.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap());
    }
    Some(result.into_iter().map(|(_, row)| row).collect())
}
#[pyfunction(signature=(data,format,path,fields,selector,descriptor,message,conversion,counter=None))]
fn extract(
    py: Python<'_>,
    data: &[u8],
    format: &str,
    path: &str,
    fields: &str,
    selector: &str,
    descriptor: &[u8],
    message: &str,
    conversion: Option<Conversion>,
    counter: Counter,
) -> PyResult<Option<Py<PyAny>>> {
    let answer = py.detach(|| {
        let scan = if conversion.is_some() { None } else { counter };
        let rows = match format {
            "html" | "embedded_json" => html(
                std::str::from_utf8(data).ok()?,
                selector,
                fields,
                scan,
                format == "embedded_json",
                path,
            )?,
            _ => {
                let fields = specs(fields)?;
                match format {
                    "json" => {
                        let (ref source, ms, prec, sort) = conversion?;
                        if prec > 9 {
                            return None;
                        }
                        let root = checked_json(data, None)?;
                        return Some(Output::Comments(convert(
                            get(&root, &parts(path)).as_array()?.iter(),
                            Some(&fields),
                            source,
                            ms,
                            prec,
                            sort,
                            counter,
                        )?));
                    }
                    "xml" => {
                        return xml(
                            std::str::from_utf8(data).ok()?,
                            path,
                            &fields,
                            counter,
                            conversion.as_ref(),
                        )
                    }
                    "protobuf" => {
                        let pool = descriptor_pool(descriptor)?;
                        let msg = DynamicMessage::decode(pool.get_message_by_name(message)?, data)
                            .ok()?;
                        protobuf(msg, path, &fields, scan)?
                    }
                    _ => return None,
                }
            }
        };
        match conversion {
            Some((ref source, ms, prec, sort)) if prec <= 9 => Some(Output::Comments(convert(
                rows.into_iter(),
                None,
                source,
                ms,
                prec,
                sort,
                counter,
            )?)),
            None => Some(Output::Rows(rows)),
            _ => None,
        }
    });
    match answer {
        None => Ok(None),
        Some(Output::Rows(rows)) => to_python(py, Value::Array(rows)).map(Some),
        Some(Output::Comments(rows)) => Ok(Some(rows.into_pyobject(py)?.into_any().unbind())),
    }
}
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(extract_json, m)?)?;
    let func = wrap_pyfunction!(extract, m)?;
    for name in [
        "extract_xml",
        "extract_html",
        "extract_embedded_json",
        "extract_protobuf",
        "convert_danmaku",
    ] {
        m.add(name, &func)?;
    }
    Ok(())
}

// 完整解码复用 pydantic-core 直接产生的 Python 对象；预编译字段路径，避免 serde 二次拷贝。
#[pyfunction(signature=(rows,fields,counter=None))]
fn extract_json<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyList>,
    fields: Vec<(String, String)>,
    counter: Counter,
) -> PyResult<Option<Bound<'py, PyList>>> {
    if rows.len() > MAX {
        return Ok(None);
    }
    let paths = fields
        .iter()
        .map(|(k, v)| {
            (
                PyString::new(py, k),
                v.split('.')
                    .map(|s| PyString::new(py, s))
                    .collect::<Vec<_>>(),
            )
        })
        .collect::<Vec<_>>();
    let out = PyList::empty(py);
    let total = rows.len();
    for (i, row) in rows.iter().enumerate() {
        let obj = PyDict::new(py);
        for (key, path) in &paths {
            let mut item = Some(row.clone());
            for part in path {
                item = match item.as_ref().and_then(|v| v.cast::<PyDict>().ok()) {
                    Some(d) => d.get_item(part)?,
                    None => None,
                };
            }
            obj.set_item(key, item)?;
        }
        out.append(obj)?;
        tick(counter, i, total);
        if i % 8192 == 8191 {
            py.detach(std::thread::yield_now);
        }
    }
    Ok(Some(out))
}
