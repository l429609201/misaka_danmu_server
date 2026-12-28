//! 返回原序列下标，避免复制整条弹幕；时间规则与 Python 编辑逻辑一致。
use std::collections::HashSet;

pub fn order(rows: &[(f64, String)], dedup: bool) -> Option<Vec<usize>> {
    order_counted(rows, dedup, None)
}
pub fn order_counted(
    rows: &[(f64, String)],
    dedup: bool,
    counter: Option<&crate::ProgressCounter>,
) -> Option<Vec<usize>> {
    let mut seen = HashSet::new();
    let mut indices = Vec::new();
    for (i, (t, m)) in rows.iter().enumerate() {
        if !t.is_finite() {
            return None;
        }
        if !dedup || seen.insert((format!("{t:.1}"), m)) {
            indices.push(i);
        }
        crate::tick(counter, i, rows.len());
    }
    indices.sort_by(|&a, &b| rows[a].0.partial_cmp(&rows[b].0).unwrap());
    Some(indices)
}

pub fn timing(
    times: &[f64],
    offset: f64,
    clamp: bool,
    scale: Option<(f64, f64)>,
) -> Option<Vec<f64>> {
    times
        .iter()
        .map(|&t| {
            let v = if let Some((src, dst)) = scale {
                // 极端指数保留 Python frexp/ldexp 路径。
                if !(1e-50..=1e50).contains(&src)
                    || !(1e-50..=1e50).contains(&dst)
                    || !(0.0..=1e50).contains(&t)
                    || (t != 0.0 && t < 1e-50)
                {
                    return None;
                }
                t * (dst / src)
            } else {
                t + offset
            };
            v.is_finite()
                .then_some(if clamp && v <= 0.0 { 0.0 } else { v })
        })
        .collect()
}

#[test]
fn stable() {
    assert_eq!(
        order(
            &[(2.0, "a".into()), (1.0, "b".into()), (1.01, "b".into())],
            true
        ),
        Some(vec![1, 0])
    );
    assert_eq!(
        timing(&[10.0], 0.0, false, Some((4.0, 2.0))),
        Some(vec![5.0])
    );
}
