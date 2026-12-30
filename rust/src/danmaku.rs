//! 仅加速可证明与参考实现一致的格式；不认识的整批返回 None。
use std::borrow::Cow;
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

/// 校验与渲染分离：组合播放仅为保留行生成字符串，播放器直接读取所需字段。
pub(crate) struct Fields<'a> {
    pub(crate) original: Option<&'a str>,
    pub time: &'a str,
    pub mode: u64,
    size: u64,
    pub color: u64,
    sent: u64,
    pool: u64,
    pub tag: Cow<'a, str>,
    id: &'a str,
    weight: u64,
}

impl Fields<'_> {
    pub fn normalized(&self) -> String {
        if let Some(p) = self.original {
            return p.to_owned();
        }
        let mut out = String::with_capacity(self.time.len() + self.tag.len() + self.id.len() + 24);
        self.write_into(&mut out);
        out
    }

    // XML 生成直接写入最终缓冲区，不为每条弹幕创建中间字符串。
    fn write_into(&self, out: &mut String) {
        if let Some(p) = self.original {
            out.push_str(p);
            return;
        }
        let Self {
            time,
            mode,
            size,
            color,
            sent,
            pool,
            tag,
            id,
            weight,
            ..
        } = self;
        write!(
            out,
            "{time},{mode},{size},{color},{sent},{pool},{tag},{id},{weight}"
        )
        .unwrap();
    }
}

pub fn normalize(p: &str, fallback: Option<&str>, cid: Option<&str>) -> Option<String> {
    Some(fields(p, fallback, cid)?.normalized())
}

// 支持标准九段、八段和无歧义的三段；保留原始时间和 ID 字符串。
pub(crate) fn fields<'a>(
    p: &'a str,
    fallback: Option<&str>,
    cid: Option<&'a str>,
) -> Option<Fields<'a>> {
    let mut parts = p.split(',');
    let time = parts.next()?;
    if !time.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        || !time.parse::<f64>().ok()?.is_finite()
    {
        return None;
    }
    let mut canonical = true;
    let mut parts = parts.inspect(|s| canonical &= s.len() <= 1 || !s.starts_with('0'));
    let mode = number(parts.next()?)?;
    let valid_mode = (1..=9).contains(&mode);
    let mode = if valid_mode { mode } else { 1 };
    let third = parts.next()?;
    let fourth = parts.next();
    let (size, color, sent, pool, source, mut id, weight) = match fourth {
        None => (25, third, 0, 0, "0", "0", None),
        Some(color) => (
            number(third)?,
            color,
            number(parts.next()?)?,
            number(parts.next()?)?,
            parts.next()?,
            parts.next()?,
            parts.next(),
        ),
    };
    if parts.next().is_some() {
        return None;
    }
    let color = number(color)?;
    // 常规九段且所有数字已是规范表示时，复用原属性，避免逐字段重新渲染。
    let canonical = canonical
        && valid_mode
        && size != 0
        && color <= 16777215
        && (id != "0" || cid.is_none())
        && source.starts_with('[')
        && weight.is_some();
    let weight = number(weight.unwrap_or("0"))?;
    let size = if size == 0 { 25 } else { size };
    let color = color.min(16777215);
    let tag = if let Some(inner) = source.strip_prefix('[').and_then(|s| s.strip_suffix(']')) {
        // 中文来源标签也是标准九段格式；仍排除 XML 特殊字符和分隔符。
        if inner.is_empty()
            || !inner
                .chars()
                .all(|c| c.is_alphanumeric() || "_.-".contains(c))
        {
            return None;
        }
        Cow::Borrowed(source)
    } else if let Some(provider) = fallback {
        if !name(provider) || !name(source) {
            return None;
        }
        Cow::Owned(format!("[{provider}]"))
    } else if name(source) {
        Cow::Borrowed(source)
    } else {
        return None;
    };
    if id == "0" {
        id = cid.unwrap_or("0");
    }
    if !name(id) {
        return None;
    }
    Some(Fields {
        original: canonical.then_some(p),
        time,
        mode,
        size,
        color,
        sent,
        pool,
        tag,
        id,
        weight,
    })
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
pub fn generate_counted<S: AsRef<str>>(
    rows: &[(S, S, Option<S>)],
    episode: u64,
    provider: &str,
    server: &str,
    tag: Option<&str>,
    counter: Option<&crate::ProgressCounter>,
) -> Option<String> {
    let mut writer = XmlWriter::new(rows.len(), episode, provider, server, tag, counter)?;
    writer.append(rows)?;
    Some(writer.finish())
}

// 跨批只保留输出缓冲区和全局进度，不持有任何输入行。
pub(crate) struct XmlWriter<'a> {
    xml: String,
    fallback: Option<&'a str>,
    alias: Option<String>,
    counter: Option<&'a crate::ProgressCounter>,
    done: usize,
    total: usize,
}

impl<'a> XmlWriter<'a> {
    pub(crate) fn new(
        total: usize,
        episode: u64,
        provider: &'a str,
        server: &str,
        tag: Option<&str>,
        counter: Option<&'a crate::ProgressCounter>,
    ) -> Option<Self> {
        if !name(provider) || !name(server) || tag.is_some_and(|s| !s.is_empty() && !name(s)) {
            return None;
        }
        let mut xml = format!("{START}{server}</chatserver><chatid>{episode}{META}{provider}</sourceprovider><datasize>{total}</datasize>");
        xml.reserve(total.saturating_mul(80).min(8 * 1024 * 1024));
        let alias = tag.filter(|s| !s.is_empty()).map(|s| format!("[{s}]"));
        Some(Self {
            xml,
            fallback: (tag == Some("")).then_some(provider),
            alias,
            counter,
            done: 0,
            total,
        })
    }

    pub(crate) fn append<S: AsRef<str>>(&mut self, rows: &[(S, S, Option<S>)]) -> Option<()> {
        let xml = &mut self.xml;
        for (p, text, cid) in rows {
            let mut attr = fields(p.as_ref(), self.fallback, cid.as_ref().map(AsRef::as_ref))?;
            if let Some(label) = &self.alias {
                attr.original = None;
                attr.tag = Cow::Borrowed(label);
            }
            xml.push_str("<d p=\"");
            attr.write_into(xml);
            xml.push('"');
            let text = text.as_ref();
            if text.is_empty() {
                xml.push_str(" />");
            } else {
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
            }
            crate::tick(self.counter, self.done, self.total);
            self.done += 1;
        }
        Some(())
    }

    pub(crate) fn finish(mut self) -> String {
        self.xml.push_str("</i>");
        self.xml
    }
}

// 严格匹配本项目生成的 XML 子集；其他声明、实体或嵌套结构交给 Python。
pub fn parse(xml: &str) -> Option<Vec<Output>> {
    let mut reader = XmlReader::new(xml)?;
    let mut rows = Vec::with_capacity((reader.remaining as usize).min(reader.rest.len() / 24));
    while !reader.finished() {
        rows.push(reader.next()?);
    }
    Some(rows)
}

pub(crate) struct XmlReader<'a> {
    provider: &'a str,
    rest: &'a str,
    remaining: u64,
}

impl<'a> XmlReader<'a> {
    pub(crate) fn new(xml: &'a str) -> Option<Self> {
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
        let rest = body.strip_suffix("</i>")?;
        Some(Self {
            provider,
            rest,
            remaining: count,
        })
    }

    // 正文与声明条数必须同时耗尽，否则下一条会失败，整批回退。
    pub(crate) fn finished(&self) -> bool {
        self.rest.is_empty() && self.remaining == 0
    }

    pub(crate) fn next(&mut self) -> Option<Output> {
        self.remaining = self.remaining.checked_sub(1)?;
        let (p, tail) = self.rest.strip_prefix("<d p=\"")?.split_once('"')?;
        let attr = fields(p, Some(self.provider), None)?;
        let t = attr.time.parse().ok()?;
        let id = attr.id;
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
            self.rest = next;
            String::new()
        } else {
            let (raw, next) = tail.strip_prefix('>')?.split_once("</d>")?;
            if raw.contains(['<', '>', '\r', '\u{fffe}', '\u{ffff}'])
                || raw.bytes().any(|b| b < 32 && b != 9 && b != 10)
            {
                return None;
            }
            self.rest = next;
            let mut text = String::with_capacity(raw.len());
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
        Some((attr.normalized(), text, t, cid))
    }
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
