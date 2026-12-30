//! 标准八/九段弹幕 XML 快路径。只接收下述严格子集，整批拒绝不确定格式。
use std::sync::Mutex;
use std::thread;

use crate::danmaku::normalize;

pub type Row = (String, String);
const SPACE: [char; 4] = [' ', '\t', '\r', '\n'];
// 一个进程最多额外启用两个 XML 工作线程；其他并发请求不排队，直接串行解析。
pub(crate) static PARALLEL_SLOT: Mutex<()> = Mutex::new(());
const PARALLEL_BYTES: usize = 512 * 1024;

fn content(raw: &str) -> Option<String> {
    if raw.contains(['<', '\r', '\u{fffe}', '\u{ffff}'])
        || raw.contains("]]>")
        || raw.bytes().any(|b| b < 32 && b != 9 && b != 10)
    {
        return None;
    }
    // 仅展开五个预定义实体一次；数字引用、未知实体由参考解析器处理。
    let mut pieces = raw.trim().split('&');
    let mut text = pieces.next()?.to_owned();
    for piece in pieces {
        let (entity, suffix) = piece.split_once(';')?;
        text.push(match entity {
            "amp" => '&',
            "lt" => '<',
            "gt" => '>',
            "quot" => '"',
            "apos" => '\'',
            _ => return None,
        });
        text.push_str(suffix);
    }
    Some(text)
}

/// 保持同时间顺序和重复 ID；遇到不兼容行不能返回部分结果。
pub fn parse(xml: &str, source: &str, skip_admin: bool) -> Option<Vec<Row>> {
    parse_counted(xml, source, skip_admin, None)
}
/// 按实际消耗的 UTF-8 字节发布进度，未提供计数器时不做进度聚合。
pub fn parse_counted(
    xml: &str,
    source: &str,
    skip_admin: bool,
    counter: Option<&crate::ProgressCounter>,
) -> Option<Vec<Row>> {
    let xml = xml.strip_prefix('\u{feff}').unwrap_or(xml);
    let xml = xml
        .strip_prefix("<?xml version=\"1.0\" encoding=\"UTF-8\"?>")
        .unwrap_or(xml);
    let body = xml
        .trim_matches(SPACE)
        .strip_prefix("<i>")?
        .strip_suffix("</i>")?
        .trim_matches(SPACE);
    let slot = (body.len() >= PARALLEL_BYTES)
        .then(|| PARALLEL_SLOT.try_lock().ok())
        .flatten();
    let mut rows =
        if let Some((_slot, parts)) = slot.and_then(|slot| Some((slot, split_body(body)?))) {
            parse_parts(parts, source, skip_admin, counter, body.len())?
        } else {
            parse_body(body, source, skip_admin, counter, body.len(), None)?
        };
    // 按原文顺序拼接后只做一次稳定排序，保持跨片同时间的相对位置。
    rows.sort_by(|a, b| a.0.total_cmp(&b.0));
    Some(rows.into_iter().map(|(_, row)| row).collect())
}

// 严格子集不允许原文含 '<'，只在完整结束标签之后切分；每片仍逐节点校验。
fn split_body(body: &str) -> Option<[&str; 3]> {
    if thread::available_parallelism().ok()?.get() < 3 {
        return None;
    }
    let third = body.len() / 3;
    let boundary = |mut at: usize| {
        while !body.is_char_boundary(at) {
            at += 1;
        }
        let (_, rest) = body[at..].split_once("</d>")?;
        Some(body.len() - rest.len())
    };
    let a = boundary(third)?;
    let b = boundary(2 * third)?;
    (a < b && b < body.len()).then(|| [&body[..a], &body[a..b], &body[b..]])
}

fn parse_parts(
    parts: [&str; 3],
    source: &str,
    skip_admin: bool,
    counter: Option<&crate::ProgressCounter>,
    total: usize,
) -> Option<Vec<(f64, Row)>> {
    let done = Mutex::new(0);
    let parse = |part| parse_body(part, source, skip_admin, counter, total, Some(&done));
    thread::scope(|scope| {
        let second = thread::Builder::new()
            .spawn_scoped(scope, || parse(parts[1]))
            .ok()?;
        let third = thread::Builder::new()
            .spawn_scoped(scope, || parse(parts[2]))
            .ok()?;
        let first = parse(parts[0]);
        let second = second.join().ok();
        let third = third.join().ok();
        let (mut rows, second, third) = (first?, second??, third??);
        rows.reserve(second.len() + third.len());
        rows.extend(second);
        rows.extend(third);
        Some(rows)
    })
}

fn parse_body(
    body: &str,
    source: &str,
    skip_admin: bool,
    counter: Option<&crate::ProgressCounter>,
    total: usize,
    done: Option<&Mutex<usize>>,
) -> Option<Vec<(f64, Row)>> {
    let mut last = body.len();
    let mut body = body.trim_start_matches(SPACE);
    let mut rows = Vec::new();
    while !body.is_empty() {
        let (p, tail) = body.strip_prefix("<d p=\"")?.split_once('"')?;
        // 即使是系统弹幕也先校验原文，防止错误 XML 被误判为成功。
        // normalize 仅接受三、八、九段；这里只需排除三段，避免再扫描所有字段。
        if p.contains('[') || p.split(',').nth(3).is_none() {
            return None;
        }
        let mut attr = normalize(p, Some(source), None)?;
        let (raw, next) = tail.strip_prefix('>')?.split_once("</d>")?;
        let text = content(raw)?;
        body = next.trim_start_matches(SPACE);
        // XML 无需预扫描，计量实际消耗的 UTF-8 字节。
        if let Some(c) = counter {
            if last - body.len() >= 32768 || body.is_empty() {
                if let Some(done) = done {
                    // 合计和原子发布在同一临界区，避免较慢的分片回写旧进度。
                    let mut sum = done.lock().ok()?;
                    *sum += last - body.len();
                    c.report(*sum, total);
                } else {
                    c.report(total - body.len(), total);
                }
                last = body.len();
            }
        }
        if text.is_empty() || (skip_admin && p.contains("admins")) {
            continue;
        }
        let (t, _) = attr.split_once(',')?;
        let time: f64 = t.parse().ok()?;
        // 两位十进制按最近偶数舍入；限制量级，以免 Python 改用指数表示。
        if time > 1e9 {
            return None;
        }
        let mut stamp = format!("{time:.2}");
        if stamp.ends_with('0') {
            stamp.pop();
        }
        let rounded: f64 = stamp.parse().ok()?;
        // 仅替换时间前缀，复用标准化后的字符串缓冲区。
        attr.replace_range(..t.len(), &stamp);
        rows.push((rounded, (attr, text)));
    }
    Some(rows)
}
