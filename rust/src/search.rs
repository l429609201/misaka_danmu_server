//! 仅加速无损候选预筛；繁简转换和最终相似度仍由原有引擎负责。
use std::collections::HashSet;

fn features(s: &str) -> (usize, bool, HashSet<char>) {
    let mut total = 0;
    let mut cjk = 0;
    let mut chars = HashSet::new();
    for c in s.chars() {
        total += 1;
        if matches!(c,'\u{4e00}'..='\u{9fff}'|'\u{3040}'..='\u{30ff}'|'\u{ac00}'..='\u{d7af}') {
            cjk += 1;
        }
        chars.insert(c);
    }
    (total, cjk as f64 > total as f64 * 0.3, chars)
}

// 短位图直接返回整数，长位图按小端字节写入，标题特征始终只提取一次。
pub enum Masks {
    Short(Vec<(u64, u64)>),
    Wide(Vec<(Vec<u8>, Vec<u8>)>),
}

pub fn masks(titles: &[String], aliases: &[String]) -> Masks {
    let refs: Vec<_> = aliases.iter().map(|a| features(a)).collect();
    let width = aliases.len().div_ceil(8);
    let mut short = Vec::new();
    let mut wide = Vec::new();
    for t in titles {
        let (len, lang, chars) = features(t);
        let mut lengths = 0u64;
        let mut disjoint = 0u64;
        let mut bytes = if width > 8 {
            Some((vec![0u8; width], vec![0u8; width]))
        } else {
            None
        };
        for (i, (size, other, set)) in refs.iter().enumerate() {
            let too_long = len.abs_diff(*size) > (*size).max(20);
            if !too_long && (*other != lang || !chars.is_disjoint(set)) {
                continue;
            }
            if let Some((a, b)) = &mut bytes {
                let dest = if too_long { a } else { b };
                dest[i / 8] |= 1 << (i % 8);
            } else if too_long {
                lengths |= 1 << i;
            } else {
                disjoint |= 1 << i;
            }
        }
        if let Some(pair) = bytes {
            wide.push(pair);
        } else {
            short.push((lengths, disjoint));
        }
    }
    if width > 8 {
        Masks::Wide(wide)
    } else {
        Masks::Short(short)
    }
}

#[test]
fn languages() {
    let Masks::Short(rows) = masks(
        &["动画".into()],
        &["电影".into(), "abc".into(), "动".into()],
    ) else {
        panic!()
    };
    assert_eq!(rows, vec![(0, 1)]);
    let Masks::Wide(rows) = masks(&["动画".into()], &vec!["电影".into(); 129]) else {
        panic!()
    };
    assert_eq!(rows[0].1[16], 1);
    assert_eq!(rows[0].1[8], 255);
}
