//! 本地弹幕季集坐标与媒体文件名解析，歧义格式交还 Python。
use regex::Regex;
use std::sync::LazyLock;

type Coordinates = (Option<u64>, Option<u64>);

fn digits(text: &str) -> (&str, &str) {
    let len = text.bytes().take_while(u8::is_ascii_digit).count();
    text.split_at(len)
}

/// 外层 None 要求 Python 重试；内层两个空值表示已确认没有季集信息。
pub fn extract(name: &str) -> Option<Coordinates> {
    // Python 的 \d 还包括各语种十进制数字；不能误将其截断为 ASCII 前缀。
    if name.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
        return None;
    }
    let mut chinese = None;
    let mut cross = None;
    let mut episode = None;
    let mut rest = name;
    // 按数字段扫描，避免长数字上反复尝试相同的后缀。
    while let Some(index) = rest.find(|c: char| c.is_ascii_digit()) {
        let current = &rest[index..];
        let before = &name[..name.len() - current.len()];
        let (number, after) = digits(current);
        rest = after;
        let value = number.parse::<u64>().ok()?;
        if before.ends_with(['S', 's']) {
            if let Some(tail) = after.strip_prefix(['E', 'e']) {
                let (ep, _) = digits(tail);
                if !ep.is_empty() {
                    return Some((Some(value), Some(ep.parse().ok()?)));
                }
            }
        }
        if chinese.is_none() && before.ends_with('第') {
            if let Some(tail) = after.strip_prefix("季第") {
                let (ep, suffix) = digits(tail);
                if !ep.is_empty() && suffix.starts_with('集') {
                    chinese = Some((value, ep.parse().ok()?));
                }
            }
        }
        if cross.is_none() {
            if let Some(tail) = after.strip_prefix('x') {
                let (ep, _) = digits(tail);
                if !ep.is_empty() {
                    cross = Some((value, ep.parse().ok()?));
                }
            }
        }
        if episode.is_none()
            && before
                .strip_suffix(['P', 'p'])
                .unwrap_or(before)
                .ends_with(['E', 'e'])
        {
            episode = Some((1, value));
        }
    }
    Some(match chinese.or(cross).or(episode) {
        Some((season, ep)) => (Some(season), Some(ep)),
        None => (None, None),
    })
}

#[cfg(feature = "python")]
use pyo3::prelude::*;

#[cfg(feature = "python")]
#[pyfunction]
fn extract_season_episode_batch(py: Python<'_>, names: Vec<String>) -> Vec<Option<Coordinates>> {
    py.detach(move || names.iter().map(|name| extract(name)).collect())
}

// 仅接受可完整消费的输入，不把前缀命中当成解析成功。片名不含数字，避免误吞季集和年份。
static NAME: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?i)^([A-Za-z\x{4e00}-\x{9fff}]+?(?:[ ._]+[A-Za-z\x{4e00}-\x{9fff}]+?)*?)",
        r"(?:[ ._]+((?:19|20)[0-9]{2})|[ ._]*\(((?:19|20)[0-9]{2})\))?",
        r"(?:[ ._-]*s([0-9]{1,2})[ ._-]*e([0-9]{1,4})(?:v[0-9]{1,2})?",
        r"|[ ._-]+s([0-9]{1,2})[ ._-]+([0-9]{1,4})",
        r"|[ ._-]*(?:第([0-9]{1,2}|[一二三四五六七八九十])季[ ._-]*)?第 *([0-9]{1,4}) *[集话話期回]",
        r"|[ ._-]+(?:s|season[ ._-]*)([0-9]{1,2})",
        r"|[ ._-]+([0-9]{1,4}))?",
        r"((?:[ ._]+(?:[0-9]{3,4}p|4k|web-dl|webrip|bluray|bd|hevc|avc|x26[45]|h26[45]|aac|flac|hdr10|hdr|sdr|nf|amzn|repack))*)$"
    )).unwrap()
});

// Python 显式季集分支按子串清洗，电影/裸集分支还会清理噪声词；两者取并集做保守排除。
static AMBIGUOUS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?i)HEVC|AVC|VC|MPEG|Xvid|DivX|DTS|Atmos|TrueHD|DD|AAC|FLAC|Vorbis|Opus|PCM|WEB|Rip|Blu|BD|Remux|TV|DVD|UHD|Dvdscr|HDR|HLG|Dolby|DoVi|DV|SDR|IMAX|",
        r"REPACK|Remastered|Extended|Uncut|Internal|Pro|HQ|CHT|CHS|GB|ENG|JPN|TC|SC|JP|Baha|Bilibili|Netflix|NF|Amazon|AMZN|DSNP|CR|Hulu|HBO|YouTube|YT|friDay|IQ|\biT\b|ABEMA|HIDIVE|Funimation|Sentai|VIU|MyVideo|CatchPlay|Viki|ADN|",
        r"PTS|JADE|AOD|CHC|BBC|XXX|DC|CD|DISK|DISC|年龄限制版|年齡限制版|修正|未删减|连载|新番|合集|招募翻译|版本|出品|台版|港版|搬运|搬運|字幕|UNRATE|WITH EXTRAS|RERIP|SUBBED|Complete|Version|OVA|ONA|Special|SP|劇場版|剧场版|OAD|Extra|YYeTs|人人影视|",
        r"[简繁中日英双雙多]+[体文语語]|繁體|简日|繁日|简中|繁中|简繁|内嵌|內嵌|内封|內封|外挂|外掛|第|之章| [IVX]+$"
    )).unwrap()
});

#[derive(Default, IntoPyObject)]
struct ParsedName<'a> {
    title: String,
    season: Option<u16>,
    episode: Option<u16>,
    is_movie: bool,
    year: Option<&'a str>,
    resolution: Option<&'a str>,
    video_codec: Option<&'a str>,
    audio_codec: Option<&'a str>,
    source: Option<&'a str>,
    team: Option<&'a str>,
    dynamic_range: Option<&'a str>,
    platform: Option<&'a str>,
    effect: Option<&'a str>,
}

#[pyfunction]
fn parse_filename(filename: &str) -> Option<ParsedName<'_>> {
    if !filename
        .chars()
        .all(|c| c.is_ascii() || ('\u{4e00}'..='\u{9fff}').contains(&c))
    {
        return None;
    }
    let name = match filename.rsplit_once('.') {
        Some((base, ext))
            if matches!(
                ext.to_ascii_lowercase().as_str(),
                "mkv"
                    | "mp4"
                    | "avi"
                    | "wmv"
                    | "flv"
                    | "ts"
                    | "m2ts"
                    | "rmvb"
                    | "rm"
                    | "mov"
                    | "webm"
                    | "mpg"
                    | "mpeg"
                    | "vob"
                    | "iso"
                    | "bdmv"
                    | "ogm"
            ) =>
        {
            base
        }
        _ => filename,
    }
    .trim_matches(' ');
    let m = NAME.captures(name)?;
    let field = |i| m.get(i).map(|v| v.as_str());
    let title = m[1]
        .split([' ', '.', '_'])
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if AMBIGUOUS.is_match(&title)
        || (!title.is_ascii() && title.chars().any(|c| c.is_ascii_alphabetic()))
    {
        return None;
    }
    // “2024第二季”中年份右侧不满足 Python 的单词边界，不能直接剥离。
    if field(2).is_some() && field(8).is_some() {
        return None;
    }
    let mut row = ParsedName {
        title,
        year: field(2).or(field(3)),
        ..Default::default()
    };
    if let Some(season) = field(4).or(field(6)).or(field(10)) {
        row.season = Some(season.parse().ok()?);
    } else if let Some(season) = field(8) {
        row.season = Some(season.parse().ok().or_else(|| {
            "一二三四五六七八九十"
                .chars()
                .position(|c| season.starts_with(c))
                .map(|n| n as u16 + 1)
        })?);
    }
    if let Some(ep) = field(5).or(field(7)).or(field(9)).or(field(11)) {
        let value = ep.parse().ok()?;
        if value >= 1900
            || (field(11).is_some()
                && (name.to_ascii_lowercase().contains("movie") || name.contains("映画")))
        {
            return None;
        }
        row.episode = Some(value);
        row.season.get_or_insert(1);
    }
    row.is_movie = row.season.is_none();
    let suffix = field(12)?;
    if field(10).is_some() && !suffix.is_empty() {
        return None;
    }
    for token in suffix.split([' ', '.', '_']).filter(|s| !s.is_empty()) {
        if token.len() == 5 && (token.starts_with("19") || token.starts_with("20")) {
            return None;
        }
        match token.to_ascii_lowercase().as_str() {
            "web-dl" | "webrip" | "bluray" | "bd" => row.source.get_or_insert(token),
            "hevc" | "avc" | "x264" | "x265" | "h264" | "h265" => {
                row.video_codec.get_or_insert(token)
            }
            "aac" | "flac" => row.audio_codec.get_or_insert(token),
            "hdr10" | "hdr" | "sdr" => row.dynamic_range.get_or_insert(token),
            "nf" | "amzn" => row.platform.get_or_insert(token),
            "repack" => row.effect.get_or_insert(token),
            "4k" => row.resolution.get_or_insert("2160p"),
            _ => row.resolution.get_or_insert(token),
        };
    }
    // 参考实现先移除末尾一段点分词再找发布组，因此 WEB-DL 也可能贡献 DL。
    let base = name
        .rsplit_once('.')
        .filter(|(_, s)| s.bytes().all(|b| b.is_ascii_alphanumeric()))
        .map_or(name, |(base, _)| base);
    if base.to_ascii_lowercase().ends_with("-dl") {
        row.team = Some(&base[base.len() - 2..]);
    } else if base.rsplit_once('-').is_some_and(|(_, word)| {
        word.starts_with(|c: char| c.is_ascii_alphabetic())
            && word.bytes().all(|b| b.is_ascii_alphanumeric())
    }) {
        return None;
    }
    Some(row)
}

/// 注册批量季集提取与完整文件名解析接口。
#[cfg(feature = "python")]
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(extract_season_episode_batch, m)?)?;
    m.add_function(wrap_pyfunction!(parse_filename, m)?)
}
