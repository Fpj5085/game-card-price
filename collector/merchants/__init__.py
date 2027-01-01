"""商家适配器注册表。"""

from .baibiandui import BaibianduiMerchant
from .buerjia import BuerjiaMerchant
from .hailuo import HailuoMerchant
from .hangzhouxizi import HangzhouxiziMerchant
from .huoqiangshou import HuoqiangshouMerchant
from .laolieren import LaolierenMerchant
from .mogushijian import MogushijianMerchant

__all__ = [
    "HailuoMerchant",
    "LaolierenMerchant",
    "HuoqiangshouMerchant",
    "HangzhouxiziMerchant",
    "BuerjiaMerchant",
    "MogushijianMerchant",
    "BaibianduiMerchant",
]
