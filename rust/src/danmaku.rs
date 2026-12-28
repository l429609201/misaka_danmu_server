//! 仅加速可证明与参考实现一致的格式；不认识的整批返回 None。
use std::fmt::Write;

const START: &str = "<?xml version='1.0' encoding='utf-8'?>\n<i><chatserver>";
const META: &str =
    "</chatid><mission>0</mission><maxlimit>2000</maxlimit><source>k-v</source><sourceprovider>";

fn name(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
}

fn number(s: &str) -> Option<u64> {
    if s.len() > 18 || !s.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    s.parse().ok()
}

// 支持标准九段、八段和无歧义的三段；保留原始时间和 ID 字符串。
pub fn normalize(p: &str, fallback: Option<&str>, cid: Option<&str>) -> Option<String> {
    let mut parts = p.split(',');
    let time = parts.next()?;
    if !time.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        || !time.parse::<f64>().ok()?.is_finite()
    {
        return None;
    }
    let mode = number(parts.next()?)?;
    let mode = if (1..=9).contains(&mode) { mode } else { 1 };
    let third = parts.next()?;
    let fourth = parts.next();
    let (size, color, sent, pool, source, mut id, weight) = match fourth {
        None => (25, third, 0, 0, "0", "0", 0),
        Some(color) => (
            number(third)?,
            color,
            number(parts.next()?)?,
            number(parts.next()?)?,
            parts.next()?,
            parts.next()?,
            number(parts.next().unwrap_or("0"))?,
        ),
    };
    if parts.next().is_some() {
        return None;
    }
    let size = if size == 0 { 25 } else { size };
    let color = number(color)?.min(16777215);
    let tag = if let Some(inner) = source.strip_prefix('[').and_then(|s| s.strip_suffix(']')) {
        // 中文来源标签也是标准九段格式；仍排除 XML 特殊字符和分隔符。
        if inner.is_empty()
            || !inner
                .chars()
                .all(|c| c.is_alphanumeric() || "_.-".contains(c))
        {
            return None;
        }
        source.to_owned()
    } else if let Some(provider) = fallback {
        if !name(provider) || !name(source) {
            return None;
        }
        format!("[{provider}]")
    } else if name(source) {
        source.to_owned()
    } else {
        return None;
    };
    if id == "0" {
        id = cid.unwrap_or("0");
    }
    if !name(id) {
        return None;
    }
    Some(format!(
        "{time},{mode},{size},{color},{sent},{pool},{tag},{id},{weight}"
    ))
}

pub type Input = (String, String, Option<String>);
pub type Output = (String, String, f64, u64);

pub fn generate(
    rows: &[Input],
    episode: u64,
    provider: &str,
    server: &str,
    tag: Option<&str>,
) -> Option<String> {
    generate_counted(rows, episode, provider, server, tag, None)
}
pub fn generate_counted(
    rows: &[Input],
    episode: u64,
    provider: &str,
    server: &str,
    tag: Option<&str>,
    counter: Option<&crate::ProgressCounter>,
) -> Option<String> {
    if !name(provider) || !name(server) || tag.is_some_and(|s| !s.is_empty() && !name(s)) {
        return None;
    }
    let mut xml = format!("{START}{server}</chatserver><chatid>{episode}{META}{provider}</sourceprovider><datasize>{}</datasize>", rows.len());
    for (i, (p, text, cid)) in rows.iter().enumerate() {
        let attr = normalize(p, (tag == Some("")).then_some(provider), cid.as_deref())?;
        let attr = if let Some(alias) = tag.filter(|s| !s.is_empty()) {
            let mut fields: Vec<_> = attr.split(',').collect();
            let label = format!("[{alias}]");
            fields[6] = &label;
            fields.join(",")
        } else {
            attr
        };
        write!(xml, "<d p=\"{attr}\"").ok()?;
        if text.is_empty() {
            xml.push_str(" />");
            crate::tick(counter, i, rows.len());
            continue;
        }
        xml.push('>');
        for ch in text.chars() {
            match ch {
                '&' => xml.push_str("&amp;"),
                '<' => xml.push_str("&lt;"),
                '>' => xml.push_str("&gt;"),
                '\t' | '\r' | '\n' => xml.push(ch),
                '\0'..='\u{1f}' | '\u{fffe}' | '\u{ffff}' => (),
                _ => xml.push(ch),
            }
        }
        xml.push_str("</d>");
        crate::tick(counter, i, rows.len());
    }
    xml.push_str("</i>");
    Some(xml)
}

// 严格匹配本项目生成的 XML 子集；其他声明、实体或嵌套结构交给 Python。
pub fn parse(xml: &str) -> Option<Vec<Output>> {
    let (server, rest) = xml
        .strip_prefix(START)?
        .split_once("</chatserver><chatid>")?;
    let (episode, rest) = rest.split_once(META)?;
    let (provider, rest) = rest.split_once("</sourceprovider><datasize>")?;
    let (count, body) = rest.split_once("</datasize>")?;
    if !name(server) || !name(provider) || !episode.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let count = number(count)?;
    let mut rest = body.strip_suffix("</i>")?;
    let mut rows = Vec::new();
    while !rest.is_empty() {
        let (p, tail) = rest.strip_prefix("<d p=\"")?.split_once('"')?;
        let attr = normalize(p, Some(provider), None)?;
        let t = attr.split(',').next()?.parse().ok()?;
        let id = attr.split(',').nth(7)?;
        let cid = if id.bytes().all(|b| b.is_ascii_digit()) {
            number(id)?
        } else if id.bytes().any(|b| b.is_ascii_alphabetic() || b == b'.') {
            // UUID 等不可转整数的来源 ID 在 p 中保留，播放器数值字段沿用默认 0。
            0
        } else {
            // 负数或带分隔符的整数字面量仍交给调用方解析。
            return None;
        };
        let text = if let Some(next) = tail.strip_prefix(" />") {
            rest = next;
            String::new()
        } else {
            let (raw, next) = tail.strip_prefix('>')?.split_once("</d>")?;
            if raw.contains(['<', '>', '\r', '\u{fffe}', '\u{ffff}'])
                || raw.bytes().any(|b| b < 32 && b != 9 && b != 10)
            {
                return None;
            }
            rest = next;
            let mut text = String::new();
            let mut pieces = raw.split('&');
            text.push_str(pieces.next()?);
            for piece in pieces {
                let (entity, suffix) = piece.split_once(';')?;
                text.push(match entity {
                    "amp" => '&',
                    "lt" => '<',
                    "gt" => '>',
                    _ => return None,
                });
                text.push_str(suffix);
            }
            text
        };
        rows.push((attr, text, t, cid));
    }
    (rows.len() as u64 == count).then_some(rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        let rows = vec![("1.5,1,255".into(), "<&>中文😃".into(), Some("23".into()))];
        let xml = generate(&rows, 31, "demo", "misaka.org", Some("")).unwrap();
        assert_eq!(
            parse(&xml).unwrap(),
            vec![(
                "1.5,1,25,255,0,0,[demo],23,0".into(),
                "<&>中文😃".into(),
                1.5,
                23
            )]
        );
        assert!(parse(&xml.replace("&lt;", "&other;")).is_none());
    }

    #[test]
    fn ambiguous_input_falls_back() {
        assert!(normalize("1,1,25,255", None, None).is_none());
        assert!(parse("<i/>").is_none());
    }
}
