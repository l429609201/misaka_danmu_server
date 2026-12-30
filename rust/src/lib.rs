//! 独立计算内核不持有 Python 对象，绑定只负责数据转换。
pub mod danmaku;
pub mod danmaku_xml;
pub mod edit;
pub mod playback;
pub mod search;

// 每次调用独占一个计数器，工作线程只发布批次边界，不持有 Python 对象。
#[cfg_attr(feature = "python", pyo3::pyclass(frozen))]
#[derive(Default)]
pub struct ProgressCounter(std::sync::atomic::AtomicU64);
impl ProgressCounter {
    pub fn report(&self, done: usize, total: usize) {
        if total <= u32::MAX as usize {
            self.0.store(
                ((total as u64) << 32) | done as u64,
                std::sync::atomic::Ordering::Relaxed,
            );
        }
    }
}
#[cfg(feature = "python")]
#[pyo3::pymethods]
impl ProgressCounter {
    #[new]
    fn new() -> Self {
        Self::default()
    }
    fn snapshot(&self) -> (u32, u32) {
        let v = self.0.load(std::sync::atomic::Ordering::Relaxed);
        (v as u32, (v >> 32) as u32)
    }
}
pub fn tick(counter: Option<&ProgressCounter>, index: usize, total: usize) {
    if let Some(c) = counter {
        if index % 512 == 0 || index + 1 == total {
            c.report(index + 1, total);
        }
    }
}

#[cfg(feature = "python")]
mod bindings;
#[cfg(feature = "python")]
mod filenames;
#[cfg(feature = "python")]
mod fusion;
#[cfg(feature = "python")]
mod grouped;
#[cfg(feature = "python")]
mod mapping;
#[cfg(feature = "python")]
mod matching;
#[cfg(feature = "python")]
mod payload;
#[cfg(feature = "python")]
mod pipeline;
#[cfg(feature = "python")]
mod plan;

#[cfg(feature = "python")]
mod extraction;
