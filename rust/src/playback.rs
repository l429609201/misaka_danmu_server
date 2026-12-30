//! 仅返回原始索引或格式化字段，随机选择和对象构造留给 Python。
#[cfg(feature = "python")]
use crate::plan::LastPlan;
#[cfg(feature = "python")]
use regex::{Regex, RegexBuilder};

pub fn sample(attrs: &[impl AsRef<str>], target: usize) -> Option<Vec<usize>> {
    if target >= attrs.len() || target == 0 {
        return None;
    }
    let mut times = Vec::with_capacity(attrs.len());
    for (i, p) in attrs.iter().enumerate() {
        let t = p.as_ref().split(',').next()?.parse::<f64>().ok()?;
        if !t.is_finite() {
            return None;
        }
        times.push((t, i));
    }
    times.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap());
    let first = times.first()?.0;
    let span = times.last()?.0 - first;
    // 同一时刻沿用参考实现的随机抽样。稀疏分桶避免按异常时长分配内存。
    if span <= 0.0 || !span.is_finite() {
        return None;
    }
    let last = ((span / 180.0).ceil() as usize).checked_sub(1)?;
    // 排序后每个非空桶都连续，直接借用切片，避免逐条查树、复制索引。
    let bucket = |t: f64| (((t - first) / 180.0) as usize).min(last);
    let groups: Vec<_> = times.chunk_by(|a, b| bucket(a.0) == bucket(b.0)).collect();
    let mut quotas: Vec<_> = groups
        .iter()
        .map(|g| ((target as u128 * g.len() as u128) / attrs.len() as u128) as usize)
        .collect();
    let mut order: Vec<_> = (0..groups.len()).collect();
    order.sort_by_key(|&i| std::cmp::Reverse(groups[i].len()));
    for i in order
        .into_iter()
        .take(target - quotas.iter().sum::<usize>())
    {
        quotas[i] += 1;
    }
    let mut indices = Vec::with_capacity(target);
    for (g, q) in groups.iter().zip(quotas) {
        if q == 0 {
            continue;
        }
        let step = g.len() as f64 / q as f64;
        for j in 0..q {
            indices.push(g.get((j as f64 * step) as usize)?.1);
        }
    }
    Some(indices)
}

pub fn output(p: &str) -> Option<String> {
    // 所有字段仍需校验，但不再生成并拆分九段中间字符串。
    let f = crate::danmaku::fields(p, None, None)?;
    let mut s = format!("{},{},{}", f.time, f.mode, f.color);
    if f.tag.starts_with('[') {
        s.push(',');
        s.push_str(&f.tag);
    }
    Some(s)
}

pub fn repeats(texts: &[String], threshold: u64) -> Option<Vec<usize>> {
    let mut out = Vec::new();
    for (i, msg) in texts.iter().enumerate() {
        if !msg.contains('X') {
            continue;
        }
        if msg.contains('\n') {
            return None;
        }
        let (prefix, digits) = msg.rsplit_once('X')?;
        // 普通英文中的 X 并非次数后缀，不能因此让整批回退。
        if digits.is_empty() || digits.bytes().any(|b| b.is_ascii() && !b.is_ascii_digit()) {
            continue;
        }
        // Unicode 数字和 Python 特殊空白按原正则判定。
        if !digits.is_ascii() || prefix.ends_with(['\u{1c}', '\u{1d}', '\u{1e}', '\u{1f}']) {
            return None;
        }
        if prefix.ends_with(char::is_whitespace) && digits.parse::<u64>().ok()? >= threshold {
            out.push(i);
        }
    }
    Some(out)
}

/// 单项和组合播放共用同一字面量匹配规则，保留采样后的顺序。
pub fn retain_literals(indices: &mut Vec<usize>, texts: &[impl AsRef<str>], words: &[String]) {
    retain_counted(indices, texts, words, None);
}
pub fn retain_counted(
    indices: &mut Vec<usize>,
    texts: &[impl AsRef<str>],
    words: &[String],
    counter: Option<&crate::ProgressCounter>,
) {
    let total = indices.len();
    let mut done = 0;
    let mut note = || {
        crate::tick(counter, done, total);
        done += 1;
    };
    // 多词合成一次匹配；限制编译内存，超限或无正则依赖时沿用逐词查找。
    #[cfg(feature = "python")]
    if (2..=4096).contains(&words.len()) && words.iter().map(String::len).sum::<usize>() <= 4096 {
        // 按完整词序列比较，避免转义及分隔符歧义。单词仍用 contains。
        static LAST: LastPlan<Vec<String>, Regex> = LastPlan::new();
        if let Some(re) = LAST.get(words, true, || {
            let pattern = words
                .iter()
                .map(|w| regex::escape(w))
                .collect::<Vec<_>>()
                .join("|");
            RegexBuilder::new(&pattern).size_limit(1 << 20).build().ok()
        }) {
            indices.retain(|&i| {
                note();
                !re.is_match(texts[i].as_ref())
            });
            return;
        }
    }
    indices.retain(|&i| {
        note();
        !words.iter().any(|w| texts[i].as_ref().contains(w))
    });
}

pub fn filter(texts: &[String], words: &[String]) -> Vec<usize> {
    let mut indices = (0..texts.len()).collect();
    retain_literals(&mut indices, texts, words);
    indices
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn boundaries() {
        assert_eq!(sample(&["180", "0", "360", "1"], 2), Some(vec![1, 0]));
        assert_eq!(
            output("1,1,25,123,0,0,[demo],0,0").unwrap(),
            "1,1,123,[demo]"
        );
        assert_eq!(repeats(&["测试 X10".into()], 10), Some(vec![0]));
    }
}
