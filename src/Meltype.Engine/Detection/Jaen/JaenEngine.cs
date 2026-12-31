// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Meltype Contributors
using System.Globalization;
using System.IO.Compression;
using System.Numerics;
using System.Reflection;

namespace Meltype.Engine.Detection.Jaen;

/// <summary>jaen: a small TCN+CRF that tags each typed key as Japanese or English.
/// Trained from scratch for Meltype-Jaen (tools/jaen). CPU inference, no reflection,
/// weights and dictionary-match vocabulary are embedded resources.</summary>
internal sealed class JaenEngine
{
    private const int Emb = 64, Channels = 96, Tags = 4, MaxLen = 128, DictDim = 12;

    private readonly float[] _embedding, _kindEmbedding, _contextEmbedding, _flagEmbedding;
    private readonly float[] _dictProj, _dictBias, _proj, _projBias;
    private readonly float[][] _convW = new float[6][], _convB = new float[6][], _normW = new float[6][], _normB = new float[6][];
    private readonly float[] _head, _headBias, _crfStart, _crfEnd, _crfTrans;
    private readonly string[] _englishWords, _japaneseWords;

    private static readonly Lazy<JaenEngine?> Instance = new(Load);

    public static JaenEngine? Shared => Instance.Value;

    private JaenEngine(BinaryReader reader, string[] english, string[] japanese)
    {
        float[] Next()
        {
            int count = reader.ReadInt32();
            var values = new float[count];
            for (int i = 0; i < count; i++) values[i] = reader.ReadSingle();
            return values;
        }
        _embedding = Next(); _kindEmbedding = Next(); _contextEmbedding = Next(); _flagEmbedding = Next();
        _dictProj = Next(); _dictBias = Next(); _proj = Next(); _projBias = Next();
        for (int layer = 0; layer < 6; layer++)
        {
            float[] raw = Next();
            var transposed = new float[raw.Length];
            for (int c = 0; c < Channels; c++)
                for (int tap = 0; tap < 3; tap++)
                    for (int k = 0; k < Channels; k++)
                        transposed[(c * 3 + tap) * Channels + k] = raw[c * Channels * 3 + k * 3 + tap];
            _convW[layer] = transposed; _convB[layer] = Next(); _normW[layer] = Next(); _normB[layer] = Next();
        }
        _head = Next(); _headBias = Next(); _crfStart = Next(); _crfEnd = Next(); _crfTrans = Next();
        _englishWords = english;
        _japaneseWords = japanese;
    }

    private static JaenEngine? Load()
    {
        try
        {
            var assembly = typeof(JaenEngine).Assembly;
            using var bin = assembly.GetManifestResourceStream("Meltype.jaen.bin");
            using var vocab = assembly.GetManifestResourceStream("Meltype.jaen-vocab.gz");
            if (bin is null || vocab is null) return null;
            using var gzip = new GZipStream(vocab, CompressionMode.Decompress);
            using var text = new StreamReader(gzip);
            int englishCount = int.Parse(text.ReadLine()!, CultureInfo.InvariantCulture);
            var english = new string[englishCount];
            for (int i = 0; i < englishCount; i++) english[i] = text.ReadLine()!;
            var japanese = new List<string>();
            while (text.ReadLine() is { } line) japanese.Add(line);
            using var reader = new BinaryReader(bin);
            if (new string(reader.ReadChars(8)) != "JAEN1\0\0\0") return null;
            return new JaenEngine(reader, english, [.. japanese]);
        }
        catch
        {
            return null;
        }
    }

    private readonly object _cacheLock = new();
    private string? _cacheKeys, _cacheContext;
    private bool[]? _cacheResult;

    private static float Dot(float[] a, int aOffset, float[] b, int bOffset, int count)
    {
        float sum = 0;
        int k = 0;
        int width = Vector<float>.Count;
        var acc = Vector<float>.Zero;
        for (; k + width <= count; k += width)
            acc += new Vector<float>(a, aOffset + k) * new Vector<float>(b, bOffset + k);
        for (int lane = 0; lane < width; lane++) sum += acc[lane];
        for (; k < count; k++) sum += a[aOffset + k] * b[bOffset + k];
        return sum;
    }

    /// <summary>Per-key English flags for the typed keys, given the text before them.</summary>
    public bool[] PredictEnglish(string keys, string contextBefore)
    {
        lock (_cacheLock)
        {
            if (_cacheResult is not null && _cacheKeys == keys && _cacheContext == contextBefore)
                return _cacheResult;
        }
        var result = new bool[keys.Length];
        for (int offset = 0; offset < keys.Length; offset += MaxLen)
        {
            int length = Math.Min(MaxLen, keys.Length - offset);
            string context = offset == 0 ? contextBefore : keys[..offset];
            PredictChunk(keys.AsSpan(offset, length), context, result.AsSpan(offset, length));
        }
        lock (_cacheLock) { _cacheKeys = keys; _cacheContext = contextBefore; _cacheResult = result; }
        return result;
    }

    private void PredictChunk(ReadOnlySpan<char> keys, string contextBefore, Span<bool> result)
    {
        int length = keys.Length;
        var dict = DictFeatures(keys);
        var x = new float[length * Channels];
        int contextKind = ContextKind(contextBefore);
        (int beforeEnglish, int recentEnglish) = ContextFlags(contextBefore);
        for (int i = 0; i < length; i++)
        {
            var embedded = new float[Emb];
            int id = keys[i] is >= ' ' and <= '~' ? keys[i] - 31 : 0;
            for (int d = 0; d < Emb; d++)
            {
                float value = _embedding[id * Emb + d] + _kindEmbedding[CharKind(keys[i]) * Emb + d]
                    + _contextEmbedding[contextKind * Emb + d]
                    + _flagEmbedding[d] * beforeEnglish + _flagEmbedding[Emb + d] * recentEnglish
                    + _dictBias[d];
                for (int f = 0; f < DictDim; f++) value += _dictProj[d * DictDim + f] * dict[i * DictDim + f];
                embedded[d] = value;
            }
            for (int c = 0; c < Channels; c++)
            {
                float value = _projBias[c];
                for (int d = 0; d < Emb; d++) value += _proj[c * Emb + d] * embedded[d];
                x[i * Channels + c] = value;
            }
        }

        int[] dilations = [1, 2, 4, 8, 16, 32];
        for (int layer = 0; layer < 6; layer++)
        {
            int dilation = dilations[layer];
            var input = (float[])x.Clone();
            var y = new float[length * Channels];
            for (int i = 0; i < length; i++)
            {
                for (int c = 0; c < Channels; c++)
                {
                    float value = _convB[layer][c];
                    for (int tap = 0; tap < 3; tap++)
                    {
                        int at = i + (tap - 1) * dilation;
                        if (at < 0 || at >= length) continue;
                        value += Dot(_convW[layer], (c * 3 + tap) * Channels, input, at * Channels, Channels);
                    }
                    y[i * Channels + c] = value;
                }
                // LayerNorm over channels, then GELU, then residual.
                double mean = 0;
                for (int c = 0; c < Channels; c++) mean += y[i * Channels + c];
                mean /= Channels;
                double variance = 0;
                for (int c = 0; c < Channels; c++)
                {
                    double diff = y[i * Channels + c] - mean;
                    variance += diff * diff;
                }
                double scale = 1.0 / Math.Sqrt(variance / Channels + 1e-5);
                for (int c = 0; c < Channels; c++)
                {
                    float normed = (float)((y[i * Channels + c] - mean) * scale) * _normW[layer][c] + _normB[layer][c];
                    x[i * Channels + c] += Gelu(normed);
                }
            }
        }

        var emit = new float[length * Tags];
        for (int i = 0; i < length; i++)
            for (int t = 0; t < Tags; t++)
            {
                float value = _headBias[t];
                for (int c = 0; c < Channels; c++) value += _head[t * Channels + c] * x[i * Channels + c];
                emit[i * Tags + t] = value;
            }
        Decode(emit, length, result);
    }

    private void Decode(float[] emit, int length, Span<bool> result)
    {
        var delta = new float[Tags];
        for (int t = 0; t < Tags; t++) delta[t] = _crfStart[t] + emit[t];
        var back = new int[length * Tags];
        for (int i = 1; i < length; i++)
        {
            var next = new float[Tags];
            for (int t = 0; t < Tags; t++)
            {
                float best = float.NegativeInfinity;
                int arg = 0;
                for (int prev = 0; prev < Tags; prev++)
                {
                    float candidate = delta[prev] + _crfTrans[prev * Tags + t];
                    if (candidate > best) { best = candidate; arg = prev; }
                }
                next[t] = best + emit[i * Tags + t];
                back[i * Tags + t] = arg;
            }
            delta = next;
        }
        int tag = 0;
        float bestFinal = float.NegativeInfinity;
        for (int t = 0; t < Tags; t++)
        {
            float candidate = delta[t] + _crfEnd[t];
            if (candidate > bestFinal) { bestFinal = candidate; tag = t; }
        }
        for (int i = length - 1; i >= 0; i--)
        {
            result[i] = tag >= 2;
            if (i > 0) tag = back[i * Tags + tag];
        }
    }

    private static float Gelu(float value)
        => 0.5f * value * (1f + Erf(value * 0.70710678f));

    // Abramowitz-Stegun 7.1.26; the tanh GELU approximation flipped borderline CRF paths.
    private static float Erf(float value)
    {
        float sign = value < 0 ? -1f : 1f;
        float x = MathF.Abs(value);
        float t = 1f / (1f + 0.3275911f * x);
        float y = 1f - (((((1.061405429f * t - 1.453152027f) * t) + 1.421413741f) * t - 0.284496736f) * t + 0.254829592f) * t * MathF.Exp(-x * x);
        return sign * y;
    }

    private static int CharKind(char c)
        => char.IsAsciiLetterLower(c) ? 0 : char.IsAsciiLetterUpper(c) ? 1 : char.IsAsciiDigit(c) ? 2 : c == ' ' ? 3 : 4;

    private static int ContextKind(string text)
    {
        if (text.Length == 0) return 0;
        char last = text[^1];
        if (last == ' ') return 3;
        if (last is '。' or '！' or '？') return 1;
        if (char.IsAsciiLetter(last)) return 4;
        return last > 0x2000 ? 2 : 5;
    }

    private static (int, int) ContextFlags(string text)
    {
        string tail = text.TrimEnd();
        int before = tail.Length > 0 && char.IsAsciiLetter(tail[^1]) ? 1 : 0;
        var words = text.Replace('。', ' ').Split(' ', StringSplitOptions.RemoveEmptyEntries);
        int recent = 0;
        for (int i = Math.Max(0, words.Length - 3); i < words.Length; i++)
            if (words[i].All(c => c < 128) && words[i].Any(char.IsAsciiLetter)) recent = 1;
        return (before, recent);
    }

    /// <summary>Dictionary-match features, same definition as tools/jaen/dict_features.py.</summary>
    private float[] DictFeatures(ReadOnlySpan<char> keys)
    {
        int length = keys.Length;
        string text = keys.ToString().ToLowerInvariant();
        var en = LanguageFeatures(Matches(_englishWords, text), length);
        var ja = LanguageFeatures(Matches(_japaneseWords, text), length);
        var rows = new float[length * DictDim];
        for (int i = 0; i < length; i++)
        {
            for (int f = 0; f < 6; f++)
            {
                rows[i * DictDim + f] = en[f][i];
                rows[i * DictDim + 6 + f] = ja[f][i];
            }
            // Order: en start/mid/end, ja start/mid/end, en lengths, ja lengths.
            (rows[i * DictDim + 3], rows[i * DictDim + 6]) = (rows[i * DictDim + 6], rows[i * DictDim + 3]);
            (rows[i * DictDim + 4], rows[i * DictDim + 7]) = (rows[i * DictDim + 7], rows[i * DictDim + 4]);
            (rows[i * DictDim + 5], rows[i * DictDim + 8]) = (rows[i * DictDim + 8], rows[i * DictDim + 5]);
        }
        return rows;
    }

    private static float[][] LanguageFeatures(List<(int Start, int End)> matches, int length)
    {
        var startAny = new float[length];
        var midAny = new float[length];
        var endAny = new float[length];
        var longestStart = new int[length];
        var longestEnd = new int[length];
        var longestCover = new int[length];
        var midDelta = new int[length + 1];
        foreach (var (start, end) in matches)
        {
            int size = end - start;
            startAny[start] = 1f;
            endAny[end - 1] = 1f;
            if (size > 2) { midDelta[start + 1]++; midDelta[end - 1]--; }
            longestStart[start] = Math.Max(longestStart[start], size);
            longestEnd[end - 1] = Math.Max(longestEnd[end - 1], size);
            for (int i = start; i < end; i++) longestCover[i] = Math.Max(longestCover[i], size);
        }
        int running = 0;
        for (int i = 0; i < length; i++)
        {
            running += midDelta[i];
            midAny[i] = running != 0 ? 1f : 0f;
        }
        float[] Scale(int[] values) => values.Select(v => Math.Min(v, 12) / 12f).ToArray();
        return [startAny, midAny, endAny, Scale(longestStart), Scale(longestEnd), Scale(longestCover)];
    }

    private static List<(int, int)> Matches(string[] words, string text)
    {
        var matches = new List<(int, int)>();
        for (int start = 0; start < text.Length; start++)
        {
            int lo = 0, hi = words.Length;
            int stop = Math.Min(text.Length, start + 18);
            for (int end = start; end < stop; end++)
            {
                string prefix = text[start..(end + 1)];
                lo = LowerBound(words, lo, hi, prefix);
                hi = UpperBound(words, lo, hi, prefix);
                if (lo >= hi) break;
                if (end - start + 1 >= 3 && words[lo] == prefix) matches.Add((start, end + 1));
            }
        }
        return matches;
    }

    // First word >= prefix, or that starts with prefix.
    private static int LowerBound(string[] words, int lo, int hi, string prefix)
    {
        while (lo < hi)
        {
            int mid = (lo + hi) / 2;
            if (string.CompareOrdinal(words[mid], prefix) < 0 && !words[mid].StartsWith(prefix, StringComparison.Ordinal))
                lo = mid + 1;
            else hi = mid;
        }
        return lo;
    }

    // First word after every word that starts with prefix.
    private static int UpperBound(string[] words, int lo, int hi, string prefix)
    {
        while (lo < hi)
        {
            int mid = (lo + hi) / 2;
            if (words[mid].StartsWith(prefix, StringComparison.Ordinal)
                || string.CompareOrdinal(words[mid], prefix) < 0)
                lo = mid + 1;
            else hi = mid;
        }
        return lo;
    }
}
