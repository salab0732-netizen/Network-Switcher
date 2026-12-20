# -*- coding: utf-8 -*-
"""تحويل الأخطاء التقنية (PowerShell/ويندوز) إلى رسائل عربية واضحة مع الخطوة التالية."""
import re

_MAP = [
    (r"access is denied|accès refusé|0x80070005|unauthorizedaccess|permission denied",
     "تم رفض الوصول — شغّل البرنامج كمسؤول"),
    (r"group policy|stratégie de groupe|policy store|gpo",
     "سياسة المجموعة (GPO) تمنع هذا التغيير — راجع مسؤول النظام"),
    (r"mpssvc|firewall service|service.*pare-feu|windows defender firewall.*not running",
     "خدمة جدار حماية ويندوز متوقفة — فعّلها أو اختر «تعطيل المحوّل» كطريقة عزل"),
    (r"no msft_netadapter|no matching msft_net|cannot find|introuvable|not found",
     "المحوّل غير موجود (رُبما فُصل أو أُعيدت تسميته) — حدّث القائمة أو اختره من الإعدادات"),
    (r"invalid (parameter|port)|paramètre (non )?valide",
     "قيمة غير صالحة في الأمر — انسخ تقرير التشخيص"),
    (r"timeout|timed out|انتهت المهلة",
     "انتهت مهلة العملية — قد تكون التغييرات مطبّقة جزئياً؛ حدّث الحالة ثم أعد المحاولة"),
    (r"constrainedlanguage|language mode|cannot invoke method",
     "PowerShell في الوضع المقيّد (AppLocker/WDAC) — البرنامج يحتاج استثناءً من مسؤول النظام"),
    (r"wmi|cim|0x8004",
     "خدمة WMI/CIM لا تستجيب — أعد تشغيل الجهاز أو أصلح مستودع WMI"),
]
_IGNORE = re.compile(r"already exists|existe déjà", re.I)


def friendly(err):
    """يُرجع رسالة عربية، أو None إن كان الخطأ لا يستحق الإظهار."""
    s = str(err or "").strip()
    if not s or _IGNORE.search(s):
        return None
    low = s.lower()
    for pat, msg in _MAP:
        if re.search(pat, low):
            return msg
    return s if len(s) <= 160 else s[:157] + "…"


def friendly_list(errs, limit=3):
    out = []
    for e in errs or []:
        m = friendly(e)
        if m and m not in out:
            out.append(m)
    return out[:limit]
