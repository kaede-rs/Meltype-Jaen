# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen モデル定義 (Phase 3)。設計 phase1-design.md §11.4 / §12。

分類型・文字ごとタグ付け (B-J/I-J/B-E/I-E の 4 タグ) + CRF。
比較対象: tcn (本命) / transformer / bigru / crf (文脈なし線形+CRF)。
全てランダム初期値から学習し、既存の事前学習モデルは使わない。

入力: 打鍵列 (ASCII 96 語彙、最大128字) + 前文脈特徴 (context_before から
導く固定長特徴: 末尾種別・BeforeEnglish・直近英単語の有無) + 文字種別。
任意で辞書マッチ特徴 (dict_features.py) も文字ごとに足せる。判定はモデルが
行い、辞書は特徴の供給だけに使う (従来の格子探索は使わない)。
前処理で確定する literal 位置は採点でマスクする (metrics.py)。
"""

import torch
from torch import nn

VOCAB = 96          # pad + 印字可能 ASCII (32..126)
EMB = 64
CHANNELS = 96
TAGS = 4            # B-J, I-J, B-E, I-E
MAX_LEN = 128
CONTEXT_KINDS = 6   # empty / ja_sentence_end / ja_other / en_space / en_word / other
CHAR_KINDS = 6      # lower / upper / digit / space / symbol / pad


def char_id(ch):
    code = ord(ch)
    return code - 31 if 32 <= code <= 126 else 0


def char_kind(ch):
    if ch.islower():
        return 0
    if ch.isupper():
        return 1
    if ch.isdigit():
        return 2
    if ch == " ":
        return 3
    return 4


def context_kind(context_before):
    text = context_before or ""
    if not text:
        return 0
    if text.endswith(" "):
        return 3
    last = text[-1]
    if last in "。！？":
        return 1
    if last.isascii() and last.isalpha():
        return 4
    if ord(last) > 0x2000:
        return 2
    return 5


def context_flags(context_before):
    """(BeforeEnglish, 直近に英単語がある) を 0/1 で返す。"""
    text = context_before or ""
    tail = text.rstrip()
    before_english = bool(tail) and tail[-1].isascii() and tail[-1].isalpha()
    recent_english = any(
        word.isascii() and any(c.isalpha() for c in word)
        for word in text.replace("。", " ").split()[-3:])
    return int(before_english), int(recent_english)


def gold_tags(labels):
    """J/E/- ラベル列 -> B-J/I-J/B-E/I-E。'-' は直前言語の I- として扱う
    (採点ではマスクされる。先頭の '-' は B-J)。"""
    tags = []
    prev = None
    for label in labels:
        lang = label if label in "JE" else (prev or "J")
        base = 0 if lang == "J" else 2
        tags.append(base if prev != lang else base + 1)
        prev = lang
    return tags


def tags_to_labels(tags):
    return "".join("J" if t < 2 else "E" for t in tags)


class CRF(nn.Module):
    """4タグ CRF。log尤度と Viterbi。pad は mask で除く。"""

    def __init__(self, tags=TAGS):
        super().__init__()
        self.start = nn.Parameter(torch.zeros(tags))
        self.end = nn.Parameter(torch.zeros(tags))
        self.trans = nn.Parameter(torch.zeros(tags, tags))

    def log_likelihood(self, emit, gold, mask):
        # emit: (B,L,T) gold: (B,L) mask: (B,L) bool
        score = self.start[gold[:, 0]] + emit[:, 0].gather(
            1, gold[:, :1]).squeeze(1)
        for t in range(1, emit.size(1)):
            step = (self.trans[gold[:, t - 1], gold[:, t]]
                    + emit[:, t].gather(1, gold[:, t:t + 1]).squeeze(1))
            score = score + step * mask[:, t]
        last = mask.sum(1) - 1
        score = score + self.end[gold.gather(1, last[:, None]).squeeze(1)]
        alpha = self.start + emit[:, 0]
        for t in range(1, emit.size(1)):
            nxt = torch.logsumexp(
                alpha[:, :, None] + self.trans[None] + emit[:, t][:, None, :],
                dim=1)
            alpha = torch.where(mask[:, t, None], nxt, alpha)
        partition = torch.logsumexp(alpha + self.end[None], dim=1)
        return (score - partition).mean()

    @torch.no_grad()
    def decode(self, emit, mask):
        # emit: (B,L,T) -> list[list[int]]
        delta = self.start + emit[:, 0]
        backpointers = []
        for t in range(1, emit.size(1)):
            cand = delta[:, :, None] + self.trans[None] + emit[:, t][:, None, :]
            best, arg = cand.max(dim=1)
            delta = torch.where(mask[:, t, None], best, delta)
            backpointers.append(arg)
        delta = delta + self.end[None]
        lengths = mask.sum(1).tolist()
        paths = []
        for b in range(emit.size(0)):
            length = int(lengths[b])
            tag = int(delta[b].argmax())
            path = [tag]
            for t in range(length - 1, 0, -1):
                tag = int(backpointers[t - 1][b, tag])
                path.append(tag)
            paths.append(path[::-1])
        return paths


class JaenBase(nn.Module):
    def __init__(self, dict_feature_dim=0):
        super().__init__()
        self.dict_feature_dim = dict_feature_dim
        self.embedding = nn.Embedding(VOCAB, EMB, padding_idx=0)
        self.kind_embedding = nn.Embedding(CHAR_KINDS, EMB)
        self.context_embedding = nn.Embedding(CONTEXT_KINDS, EMB)
        self.flag_embedding = nn.Embedding(2, EMB)  # BeforeEnglish / 直近英単語
        self.dict_proj = (nn.Linear(dict_feature_dim, EMB)
                          if dict_feature_dim else None)
        self.dropout = nn.Dropout(0.1)
        self.crf = CRF()

    def embed(self, ids, kinds, context, flags, dict_features=None):
        x = self.embedding(ids) + self.kind_embedding(kinds)
        if self.dict_proj is not None:
            if dict_features is None:
                raise ValueError("dict_features が必要です")
            x = x + self.dict_proj(dict_features)
        x = self.dropout(x)
        ctx = self.context_embedding(context)
        ctx = ctx + self.flag_embedding.weight[0] * flags[:, 0:1]
        ctx = ctx + self.flag_embedding.weight[1] * flags[:, 1:2]
        return x + ctx[:, None, :]

    def emissions(self, ids, kinds, context, flags, mask,
                  dict_features=None):
        raise NotImplementedError

    def loss(self, ids, kinds, context, flags, gold, mask,
             dict_features=None):
        emit = self.emissions(ids, kinds, context, flags, mask,
                              dict_features)
        return -self.crf.log_likelihood(emit, gold, mask)

    @torch.no_grad()
    def predict(self, ids, kinds, context, flags, mask,
                dict_features=None):
        emit = self.emissions(ids, kinds, context, flags, mask,
                              dict_features)
        return self.crf.decode(emit, mask)


class TCN(JaenBase):
    """dilated TCN 6層 (dilation 1..32、カーネル3、チャネル96) + CRF。"""

    def __init__(self, dict_feature_dim=0):
        super().__init__(dict_feature_dim)
        self.proj = nn.Linear(EMB, CHANNELS)
        self.convs = nn.ModuleList(
            nn.Conv1d(CHANNELS, CHANNELS, 3, padding=d, dilation=d)
            for d in (1, 2, 4, 8, 16, 32))
        self.norms = nn.ModuleList(
            nn.LayerNorm(CHANNELS) for _ in self.convs)
        self.residual_dropout = nn.Dropout(0.1)
        self.head = nn.Linear(CHANNELS, TAGS)

    def emissions(self, ids, kinds, context, flags, mask,
                  dict_features=None):
        x = self.proj(self.embed(ids, kinds, context, flags,
                                 dict_features))
        # pad 位置を毎層ゼロに保つ。残すとバッチ内の最長系列に依存して
        # 同じ入力の判定が変わる (単体推論とバッチ推論で結果がずれる)。
        keep = mask[:, :, None].to(x.dtype)
        x = x * keep
        for conv, norm in zip(self.convs, self.norms):
            y = conv(x.transpose(1, 2)).transpose(1, 2)
            x = (x + self.residual_dropout(
                torch.nn.functional.gelu(norm(y)))) * keep
        return self.head(x)


class TCNWide(TCN):
    """dilated TCN 7層 (dilation 1..64、カーネル3、チャネル160) + CRF。

    容量上限 1M の範囲で広げた版。受容野 255 字。
    """

    def __init__(self, dict_feature_dim=0):
        JaenBase.__init__(self, dict_feature_dim)
        channels = 160
        self.proj = nn.Linear(EMB, channels)
        self.convs = nn.ModuleList(
            nn.Conv1d(channels, channels, 3, padding=d, dilation=d)
            for d in (1, 2, 4, 8, 16, 32, 64))
        self.norms = nn.ModuleList(
            nn.LayerNorm(channels) for _ in self.convs)
        self.residual_dropout = nn.Dropout(0.1)
        self.head = nn.Linear(channels, TAGS)


class Transformer(JaenBase):
    """小型 Transformer d96・3層・4head・ff192 + CRF。"""

    def __init__(self, dict_feature_dim=0):
        super().__init__(dict_feature_dim)
        self.proj = nn.Linear(EMB, CHANNELS)
        self.pos = nn.Embedding(MAX_LEN, CHANNELS)
        layer = nn.TransformerEncoderLayer(
            CHANNELS, 4, dim_feedforward=192, dropout=0.1,
            batch_first=True, activation="gelu")
        self.encoder = nn.TransformerEncoder(
            layer, 3, enable_nested_tensor=False)
        self.head = nn.Linear(CHANNELS, TAGS)

    def emissions(self, ids, kinds, context, flags, mask,
                  dict_features=None):
        x = self.proj(self.embed(ids, kinds, context, flags,
                                 dict_features))
        x = x + self.pos.weight[:ids.size(1)][None]
        x = self.encoder(x, src_key_padding_mask=~mask)
        return self.head(x)


class BiGRU(JaenBase):
    """BiGRU hidden96 双方向 + CRF。"""

    def __init__(self, dict_feature_dim=0):
        super().__init__(dict_feature_dim)
        self.gru = nn.GRU(EMB, CHANNELS, batch_first=True,
                          bidirectional=True)
        self.head = nn.Linear(CHANNELS * 2, TAGS)

    def emissions(self, ids, kinds, context, flags, mask,
                  dict_features=None):
        x = self.embed(ids, kinds, context, flags, dict_features)
        lengths = mask.sum(1).cpu()
        packed = nn.utils.rnn.pack_padded_sequence(
            x, lengths, batch_first=True, enforce_sorted=False)
        y, _ = self.gru(packed)
        y, _ = nn.utils.rnn.pad_packed_sequence(
            y, batch_first=True, total_length=ids.size(1))
        return self.head(y)


class CRFOnly(JaenBase):
    """文脈なし線形 emission + CRF (文字と前文脈特徴だけ)。"""

    def __init__(self, dict_feature_dim=0):
        super().__init__(dict_feature_dim)
        self.head = nn.Linear(EMB, TAGS)

    def emissions(self, ids, kinds, context, flags, mask,
                  dict_features=None):
        return self.head(self.embed(ids, kinds, context, flags,
                                    dict_features))


ARCHITECTURES = {
    "tcn": TCN,
    "tcn-wide": TCNWide,
    "transformer": Transformer,
    "bigru": BiGRU,
    "crf": CRFOnly,
}
