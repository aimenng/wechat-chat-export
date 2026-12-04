# -*- coding: utf-8 -*-
"""脱敏导出：昵称代号化 + 手机号/身份证/银行卡/邮箱 PII 模糊化

apply(msgs, self_id, peer_id) -> (msgs2, mapping, display)
  msgs2   脱敏后的消息副本（原对象不被修改）
  mapping {"昵称/账号/手机号...": "代号/掩码"} 映射（可销毁）
  display {"self": 代号, "peer": 代号} 供渲染/目录命名使用
"""
import copy
import re

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _mask_phone(m):
    s = m.group(0)
    return s[:3] + "****" + s[-4:]


def _mask_card(m):
    s = m.group(0)
    return s[:4] + "****" + s[-4:]


def _mask_id(m):
    s = m.group(0)
    return s[:4] + "**********" + s[-4:]


def _mask_email(m):
    u, d = m.group(1), m.group(2)
    return (u[:1] if u else "*") + "***@" + d


PII_RULES = [
    (re.compile(r"1[3-9]\d{9}"), _mask_phone),                       # 手机号
    (re.compile(r"\d{17}[\dXx]"), _mask_id),                          # 身份证
    (re.compile(r"\b\d{13,19}\b"), _mask_card),                       # 银行卡
    (re.compile(r"([\w.+-]+)@([A-Za-z0-9-]+\.[A-Za-z0-9.-]+)"), _mask_email),  # 邮箱
]


def mask_pii(text, mapping):
    if not isinstance(text, str):
        return text
    for pat, fn in PII_RULES:
        def repl(m):
            masked = fn(m)
            mapping.setdefault(m.group(0), masked)
            return masked
        text = pat.sub(repl, text)
    return text


def apply(msgs, self_id, peer_id):
    mapping = {}
    display = {"self": "用户A", "peer": "用户B"}
    mapping[peer_id] = display["peer"]
    if self_id:
        mapping[self_id] = display["self"]
    out = []
    for m in msgs:
        m2 = copy.deepcopy(m)
        if m2.get("sender_username") == self_id:
            m2["sender_username"] = display["self"]
        elif m2.get("sender_username"):
            m2["sender_username"] = display["peer"]
        for k in ("content",):
            if k in m2 and isinstance(m2[k], str):
                m2[k] = mask_pii(m2[k], mapping)
        out.append(m2)
    return out, mapping, display
