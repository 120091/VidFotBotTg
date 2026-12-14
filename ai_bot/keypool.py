"""Пул ключей: по кругу, с «остыванием» ключа при лимите (429) и отключением при 401/403."""
import time

import config


class KeyPool:
    def __init__(self, provider, keys):
        self.provider, self.keys = provider, list(keys)
        self.cool = {}            # ключ -> unix-время, до которого не трогаем
        self.dead = {}            # ключ -> до какого времени считаем нерабочим
        self.used = {k: 0 for k in self.keys}
        self.errors = {k: 0 for k in self.keys}
        self._i = 0

    def available(self):
        now = time.time()
        return [k for k in self.keys if self.cool.get(k, 0) <= now and self.dead.get(k, 0) <= now]

    def pick(self):
        ok = self.available()
        if not ok:
            return None
        self._i = (self._i + 1) % len(ok)
        k = ok[self._i]
        self.used[k] += 1
        return k

    def penalize(self, key, status, retry_after=None):
        self.errors[key] = self.errors.get(key, 0) + 1
        if status == 429:
            self.cool[key] = time.time() + max(5, min(retry_after or 60, 900))
        elif status in (401, 403):
            self.dead[key] = time.time() + 3600
        elif status >= 500:
            self.cool[key] = time.time() + 10

    def status(self):
        now = time.time()
        out = []
        for i, k in enumerate(self.keys, 1):
            state = "ok"
            if self.dead.get(k, 0) > now:
                state = "invalid"
            elif self.cool.get(k, 0) > now:
                state = f"limit {int(self.cool[k] - now)}s"
            out.append((f"{self.provider}#{i}", state, self.used[k], self.errors[k]))
        return out


POOLS = {name: KeyPool(name, keys) for name, keys in config.KEYS.items()}


def pool(name):
    return POOLS[name]
