"""采集器基类：独立限速器、直连会话、自动回退代理与指数退避重试。"""

from __future__ import annotations

import logging
import os
import random
import socket
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

import requests

from ..config import (
    DEFAULT_FALLBACK_PROXY_PORT,
    DEFAULT_MAX_DELAY,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MIN_DELAY,
    DEFAULT_TIMEOUT,
)

logger = logging.getLogger("card_price")


def safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def safe_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _probe_local_proxy(host: str = "127.0.0.1", port: int = DEFAULT_FALLBACK_PROXY_PORT, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class RateLimiter:
    """每个商家独立的温柔限速器。"""

    def __init__(self, min_delay: float = DEFAULT_MIN_DELAY, max_delay: float = DEFAULT_MAX_DELAY) -> None:
        self.min_delay = max(0.2, float(min_delay))
        self.max_delay = max(self.min_delay, float(max_delay))
        self._last_ts: float = 0.0

    def wait(self) -> float:
        if self._last_ts > 0:
            target_gap = random.uniform(self.min_delay, self.max_delay)
            elapsed = time.monotonic() - self._last_ts
            sleep_for = target_gap - elapsed
            if sleep_for > 0:
                time.sleep(sleep_for)
        self._last_ts = time.monotonic()
        return self._last_ts


class BaseMerchant(ABC):
    code: str = ""
    name: str = ""

    def __init__(
        self,
        min_delay: float = DEFAULT_MIN_DELAY,
        max_delay: float = DEFAULT_MAX_DELAY,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        proxy: Optional[str] = None,
        fallback_proxy: Optional[str] = None,
        refresh_cache: bool = False,
    ) -> None:
        self.limiter = RateLimiter(min_delay=min_delay, max_delay=max_delay)
        self.timeout = timeout
        self.max_retries = max_retries
        self.explicit_proxy = proxy
        self.fallback_proxy_hint = fallback_proxy or os.environ.get("CARD_FALLBACK_PROXY", "").strip() or None
        self.using_fallback_proxy = False
        self.refresh_cache = refresh_cache

        self.session = requests.Session()
        # 严格直连，避免本机海外代理变量干扰国内商家接口
        self.session.trust_env = False
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}

    def _try_enable_fallback_proxy(self) -> bool:
        if self.explicit_proxy or self.using_fallback_proxy:
            return False

        candidate = self.fallback_proxy_hint
        if not candidate and DEFAULT_FALLBACK_PROXY_PORT > 0:
            if _probe_local_proxy("127.0.0.1", DEFAULT_FALLBACK_PROXY_PORT):
                candidate = f"http://127.0.0.1:{DEFAULT_FALLBACK_PROXY_PORT}"

        if candidate:
            self.session.proxies = {"http": candidate, "https": candidate}
            self.using_fallback_proxy = True
            logger.warning("[%s] 直连失败，已自动切换至回退代理: %s", self.name, candidate)
            return True
        return False

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        retry_empty_body: bool = False,
    ) -> Dict[str, Any]:
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 2):
            self.limiter.wait()
            try:
                resp = self.session.request(
                    method=method.upper(),
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    data=data,
                    timeout=self.timeout,
                )
                if resp.status_code >= 500 and attempt < self.max_retries:
                    backoff = (1.5 ** attempt) * 1.5
                    logger.warning("[%s] HTTP %s，%.1fs 后重试 (%d/%d): %s", self.name, resp.status_code, backoff, attempt + 1, self.max_retries, url)
                    time.sleep(backoff)
                    continue
                resp.raise_for_status()
                text = resp.text.strip()
                if not text:
                    if retry_empty_body and attempt < self.max_retries:
                        backoff = (1.5 ** attempt) * 2.0
                        logger.warning("[%s] 200 空响应疑似临时限流，%.1fs 后重试 (%d/%d)", self.name, backoff, attempt + 1, self.max_retries)
                        time.sleep(backoff)
                        continue
                    return {}
                return resp.json()
            except (requests.ConnectTimeout, requests.ConnectionError) as exc:
                last_err = exc
                if self.using_fallback_proxy:
                    # 回退代理自身异常（如 SSL EOF），切回直连再试
                    self.session.proxies = {}
                    self.using_fallback_proxy = False
                    logger.warning("[%s] 回退代理连接异常，切回直连重试: %s", self.name, exc)
                    continue
                if attempt < self.max_retries:
                    if isinstance(exc, requests.ConnectTimeout) and attempt >= 1:
                        if self._try_enable_fallback_proxy():
                            continue
                    backoff = (1.5 ** attempt) * 1.2
                    logger.warning("[%s] 网络超时/错误 (%s)，%.1fs 后重试 (%d/%d)", self.name, exc, backoff, attempt + 1, self.max_retries)
                    time.sleep(backoff)
                    continue
                if self._try_enable_fallback_proxy():
                    continue
                raise
            except requests.Timeout as exc:
                last_err = exc
                if attempt < self.max_retries:
                    backoff = (1.5 ** attempt) * 1.5
                    logger.warning("[%s] 读取超时 (%s)，%.1fs 后重试 (%d/%d)", self.name, exc, backoff, attempt + 1, self.max_retries)
                    time.sleep(backoff)
                    continue
                raise
            except requests.RequestException as exc:
                last_err = exc
                raise
        raise RuntimeError(f"[{self.name}] 请求失败: {last_err}")

    @abstractmethod
    def search(self, keyword: str, platform: str = "NS", page: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
        """返回列表原始条目。"""

    @abstractmethod
    def fetch_detail(self, list_item: Dict[str, Any], platform: str = "NS") -> Optional[Dict[str, Any]]:
        """拉取详情并转换为统一落库结构。"""
