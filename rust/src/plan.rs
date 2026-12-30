//! 每类规则只复用最近一个小型计划；不保留输入行、Python 对象或进度。
use std::borrow::Borrow;
use std::sync::{Arc, Mutex};

pub(crate) struct LastPlan<K, V>(Mutex<Option<(K, Arc<V>)>>);

impl<K, V> LastPlan<K, V> {
    /// 建立空槽；各调用点单独限定可复用的规则大小。
    pub(crate) const fn new() -> Self {
        Self(Mutex::new(None))
    }

    /// 完整匹配规则；超限只跳过复用，编译失败不替换已有计划。
    pub(crate) fn get<Q: ?Sized + Eq + ToOwned<Owned = K>>(
        &self,
        key: &Q,
        cacheable: bool,
        build: impl FnOnce() -> Option<V>,
    ) -> Option<Arc<V>>
    where
        K: Borrow<Q>,
    {
        if !cacheable {
            return build().map(Arc::new);
        }
        if let Ok(slot) = self.0.lock() {
            if let Some((_, plan)) = slot.as_ref().filter(|(k, _)| k.borrow() == key) {
                return Some(Arc::clone(plan));
            }
        }
        // 允许并发冷启动重复编译，避免把解码、匹配和旧计划析构串行化。
        let plan = Arc::new(build()?);
        let entry = (key.to_owned(), Arc::clone(&plan));
        let _old = self.0.lock().ok().and_then(|mut slot| slot.replace(entry));
        Some(plan)
    }
}
