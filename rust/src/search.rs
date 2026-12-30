//! 仅加速无损候选预筛；繁简转换和最终相似度仍由原有引擎负责。
use std::collections::{HashMap, HashSet};

fn scan(s: &str, mut visit: impl FnMut(char)) -> (usize, bool) {
    let mut total = 0;
    let mut cjk = 0;
    for c in s.chars() {
        total += 1;
        if matches!(c,'\u{4e00}'..='\u{9fff}'|'\u{3040}'..='\u{30ff}'|'\u{ac00}'..='\u{d7af}') {
            cjk += 1;
        }
        visit(c);
    }
    (total, cjk as f64 > total as f64 * 0.3)
}

fn features(s: &str) -> (usize, bool, HashSet<char>) {
    let mut chars = HashSet::new();
    let (len, lang) = scan(s, |c| {
        chars.insert(c);
    });
    (len, lang, chars)
}

// 短位图直接返回整数，长位图按小端字节写入，标题特征始终只提取一次。
pub enum Masks {
    Short(Vec<(u64, u64)>),
    Wide(Vec<(Vec<u8>, Vec<u8>)>),
}

pub fn masks(titles: &[String], aliases: &[String]) -> Masks {
    if aliases.len() <= 64 {
        // 每个字符映射到含它的全部别名；逐标题扫描一次，不再为每条构造集合。
        let mut symbols = HashMap::<char, u64>::new();
        let mut languages = [0u64; 2];
        let mut limits = Vec::with_capacity(aliases.len());
        for (i, alias) in aliases.iter().enumerate() {
            let bit = 1u64 << i;
            let (len, lang) = scan(alias, |c| *symbols.entry(c).or_default() |= bit);
            languages[lang as usize] |= bit;
            // 长度差上限至少为别名自身长度，因此只有更长的标题可能被排除。
            limits.push(len + len.max(20));
        }
        let mut rows = Vec::with_capacity(titles.len());
        for title in titles {
            let mut shared = 0;
            let (len, lang) = scan(title, |c| shared |= symbols.get(&c).copied().unwrap_or(0));
            let mut lengths = 0;
            for (i, &limit) in limits.iter().enumerate() {
                lengths |= u64::from(len > limit) << i;
            }
            rows.push((lengths, languages[lang as usize] & !shared & !lengths));
        }
        return Masks::Short(rows);
    }
    // 宽位图保留稀疏字符集合，避免为每个不同字符分配整张宽位图。
    let refs: Vec<_> = aliases.iter().map(|a| features(a)).collect();
    let width = aliases.len().div_ceil(8);
    let mut wide = Vec::with_capacity(titles.len());
    for t in titles {
        let (len, lang, chars) = features(t);
        let mut lengths = vec![0u8; width];
        let mut disjoint = vec![0u8; width];
        for (i, (size, other, set)) in refs.iter().enumerate() {
            let too_long = len.abs_diff(*size) > (*size).max(20);
            if !too_long && (*other != lang || !chars.is_disjoint(set)) {
                continue;
            }
            let dest = if too_long {
                &mut lengths
            } else {
                &mut disjoint
            };
            dest[i / 8] |= 1 << (i % 8);
        }
        wide.push((lengths, disjoint));
    }
    Masks::Wide(wide)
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
