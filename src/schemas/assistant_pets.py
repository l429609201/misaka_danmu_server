"""形象库、导入器及上传接口共享的资源限制。"""

SLOTS = {'idle', 'avatar', 'queued', 'working', 'paused', 'thinking', 'tool', 'happy',
         'sad', 'surprised', 'talking', 'greeting', 'walk', 'peekLeft', 'peekRight'}
MAX_BYTES = 6 * 1024 * 1024
MAX_UPLOAD = 32 * 1024 * 1024
