// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Meltype Contributors
// jaen GPU スパイク (設計 phase1-design.md §12.1)。
// ダミーTCN (設計 §11.4 と同形、ランダム重み) で
//   CPU: 自前実装相当の素朴な fp32 実装 (製品は int8 自前実装の予定で、
//        この数値は上限側の目安。差は Phase 4 で再測する)
//   GPU: ONNX (opset 20) + ONNX Runtime DirectML EP
// を比べ、系列長別 p50/p95 (CRF Viterbi 込み end-to-end が主指標)、
// 初期化時間、常駐メモリ増分、演算子の EP 配置、logit 一致を
// jaen-spike-result.json に書く。配布増分は run-spike.ps1 が publish
// 出力の実サイズを同じ JSON に追記する。
using System.Diagnostics;
using System.Text.Json;
using Microsoft.ML.OnnxRuntime;
using Microsoft.ML.OnnxRuntime.Tensors;

const int Emb = 64, Tags = 4;
var lengths = new[] { 16, 32, 64, 128 };
var baseDir = AppContext.BaseDirectory;
var weights = Weights.Load(Path.Combine(baseDir, "weights.bin"));
var rng = new Random(20261229);

long WorkingSet() => Process.GetCurrentProcess().WorkingSet64;
var result = new Dictionary<string, object?>
{
    ["environment"] = new Dictionary<string, object?>
    {
        ["os"] = Environment.OSVersion.ToString(),
        ["machine"] = Environment.MachineName,
        ["processors"] = Environment.ProcessorCount,
        ["dotnet"] = Environment.Version.ToString(),
        ["ort_version"] = typeof(InferenceSession).Assembly.GetName().Version?.ToString(),
        ["note"] = "GPU型番・ドライバ・電源状態は結果と一緒に手で添えてほしい",
    },
};

// ---- CPU 自前相当 ----
var cpu = new Dictionary<string, object?>();
var cpuLogits = new Dictionary<int, float[]>();
foreach (var length in lengths)
{
    var ids = RandomIds(rng, length);
    for (var i = 0; i < 50; i++) CpuTcn.Run(weights, ids);
    var times = new List<double>();
    float[] logits = [];
    for (var i = 0; i < 1000; i++)
    {
        var sw = Stopwatch.StartNew();
        logits = CpuTcn.Run(weights, ids);
        CpuTcn.Viterbi(logits, length);
        times.Add(sw.Elapsed.TotalMilliseconds);
    }
    cpuLogits[length] = logits;
    cpu[length.ToString()] = Percentiles(times);
}
result["cpu_fp32_prototype"] = cpu;

// ---- GPU (ORT DirectML) ----
var gpu = new Dictionary<string, object?>();
try
{
    var beforeInit = WorkingSet();
    var initWatch = Stopwatch.StartNew();
    using var options = new SessionOptions
    {
        GraphOptimizationLevel = GraphOptimizationLevel.ORT_ENABLE_ALL,
        EnableProfiling = true,
        ProfileOutputPathPrefix = Path.Combine(baseDir, "jaen-spike-profile"),
    };
    options.AppendExecutionProvider_DML(0);
    using var session = new InferenceSession(
        Path.Combine(baseDir, "dummy.onnx"), options);
    initWatch.Stop();
    gpu["init_ms"] = Math.Round(initWatch.Elapsed.TotalMilliseconds, 1);
    gpu["working_set_delta_init_bytes"] = WorkingSet() - beforeInit;

    var maxDiff = 0.0;
    var argmaxAgree = 0;
    var argmaxTotal = 0;
    foreach (var length in lengths)
    {
        var ids = RandomIds(new Random(20261229), length);
        // CPU 側と同じ入力で logit を比べるため、CPU も同じ ids で再計算
        var cpuOut = CpuTcn.Run(weights, ids);
        using var idTensor = OrtValue.CreateTensorValueFromMemory(
            ids.Select(i => (long)i).ToArray(), new long[] { 1, length });
        using var kindTensor = OrtValue.CreateTensorValueFromMemory(
            new long[length], new long[] { 1, length });
        using var ctxTensor = OrtValue.CreateTensorValueFromMemory(
            new float[Emb], new long[] { 1, 1, Emb });
        var inputs = new Dictionary<string, OrtValue>
        {
            ["ids"] = idTensor, ["kinds"] = kindTensor, ["ctx"] = ctxTensor,
        };
        float[] gpuOut = [];
        for (var i = 0; i < 50; i++)
            gpuOut = RunOnce(session, inputs);
        var times = new List<double>();
        for (var i = 0; i < 1000; i++)
        {
            var sw = Stopwatch.StartNew();
            gpuOut = RunOnce(session, inputs);
            CpuTcn.Viterbi(gpuOut, length);
            times.Add(sw.Elapsed.TotalMilliseconds);
        }
        gpu[length.ToString()] = Percentiles(times);
        for (var i = 0; i < cpuOut.Length; i++)
            maxDiff = Math.Max(maxDiff, Math.Abs(cpuOut[i] - gpuOut[i]));
        for (var t = 0; t < length; t++)
        {
            argmaxTotal++;
            if (Argmax(cpuOut, t) == Argmax(gpuOut, t)) argmaxAgree++;
        }
    }
    gpu["working_set_delta_steady_bytes"] = WorkingSet() - beforeInit;
    gpu["logit_max_abs_diff_vs_cpu"] = maxDiff;
    gpu["argmax_agreement"] = (double)argmaxAgree / argmaxTotal;
    var profile = session.EndProfiling();
    gpu["operator_providers"] = OperatorProviders(profile);
}
catch (Exception ex)
{
    // DirectML が使えないこと自体が結果。代替判断の材料として残す
    gpu["error"] = ex.GetType().Name + ": " + ex.Message;
}
result["gpu_ort_directml"] = gpu;

var json = JsonSerializer.Serialize(result,
    new JsonSerializerOptions { WriteIndented = true });
var outPath = Path.Combine(Directory.GetCurrentDirectory(),
    "jaen-spike-result.json");
File.WriteAllText(outPath, json);
Console.WriteLine(json);
Console.WriteLine($"結果: {outPath}");

static int[] RandomIds(Random rng, int length) =>
    Enumerable.Range(0, length).Select(_ => rng.Next(1, 96)).ToArray();

static float[] RunOnce(InferenceSession session,
    Dictionary<string, OrtValue> inputs)
{
    using var outputs = session.Run(new RunOptions(), inputs,
        new[] { "logits" });
    return outputs[0].GetTensorDataAsSpan<float>().ToArray();
}

static int Argmax(float[] logits, int t)
{
    var best = 0;
    for (var i = 1; i < Tags; i++)
        if (logits[t * Tags + i] > logits[t * Tags + best]) best = i;
    return best;
}

static Dictionary<string, object?> Percentiles(List<double> times)
{
    times.Sort();
    return new Dictionary<string, object?>
    {
        ["p50_ms"] = Math.Round(times[times.Count / 2], 3),
        ["p95_ms"] = Math.Round(times[(int)(times.Count * 0.95)], 3),
        ["max_ms"] = Math.Round(times[^1], 3),
        ["reps"] = times.Count,
    };
}

static Dictionary<string, int> OperatorProviders(string profilePath)
{
    // プロファイル JSON の node イベントから provider 別件数を数える
    var counts = new Dictionary<string, int>();
    try
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(profilePath));
        foreach (var ev in doc.RootElement.EnumerateArray())
        {
            if (ev.TryGetProperty("args", out var args)
                && args.TryGetProperty("provider", out var provider))
            {
                var name = provider.GetString() ?? "?";
                counts[name] = counts.GetValueOrDefault(name) + 1;
            }
        }
    }
    catch (Exception ex)
    {
        counts["profile_parse_error: " + ex.Message] = 0;
    }
    return counts;
}

/// <summary>weights.bin (make_dummy.py と同じ順序) の読み込み。</summary>
internal sealed class Weights
{
    private const int Emb = 64, Channels = 96, Tags = 4;
    public required float[] Embedding, KindEmbedding, ProjW, ProjB, HeadW, HeadB;
    public required float[][] ConvW, ConvB, NormW, NormB;

    public static Weights Load(string path)
    {
        var bytes = File.ReadAllBytes(path);
        var all = new float[bytes.Length / 4];
        Buffer.BlockCopy(bytes, 0, all, 0, bytes.Length);
        var at = 0;
        float[] Take(int n)
        {
            var part = all.AsSpan(at, n).ToArray();
            at += n;
            return part;
        }
        var w = new Weights
        {
            Embedding = Take(96 * Emb),
            KindEmbedding = Take(6 * Emb),
            ProjW = Take(Emb * Channels),
            ProjB = Take(Channels),
            ConvW = new float[6][], ConvB = new float[6][],
            NormW = new float[6][], NormB = new float[6][],
            HeadW = null!, HeadB = null!,
        };
        for (var i = 0; i < 6; i++)
        {
            w.ConvW[i] = Take(Channels * Channels * 3);
            w.ConvB[i] = Take(Channels);
            w.NormW[i] = Take(Channels);
            w.NormB[i] = Take(Channels);
        }
        w.HeadW = Take(Channels * Tags);
        w.HeadB = Take(Tags);
        return w;
    }
}

/// <summary>CPU 自前実装相当の素朴な fp32 TCN + CRF Viterbi (遷移は 0)。</summary>
internal static class CpuTcn
{
    private const int Emb = 64, Channels = 96, Tags = 4;

    public static float[] Run(Weights w, int[] ids)
    {
        var length = ids.Length;
        var x = new float[length * Channels];
        for (var t = 0; t < length; t++)
            for (var c = 0; c < Channels; c++)
            {
                var sum = w.ProjB[c];
                for (var e = 0; e < Emb; e++)
                    sum += (w.Embedding[ids[t] * Emb + e]
                            + w.KindEmbedding[e]) * w.ProjW[e * Channels + c];
                x[t * Channels + c] = sum;
            }
        var dilations = new[] { 1, 2, 4, 8, 16, 32 };
        for (var layer = 0; layer < 6; layer++)
        {
            var d = dilations[layer];
            var y = new float[length * Channels];
            for (var t = 0; t < length; t++)
                for (var c = 0; c < Channels; c++)
                {
                    var sum = w.ConvB[layer][c];
                    for (var k = 0; k < 3; k++)
                    {
                        var src = t + (k - 1) * d;
                        if (src < 0 || src >= length) continue;
                        var wBase = (c * Channels) * 3 + k;
                        for (var i = 0; i < Channels; i++)
                            sum += x[src * Channels + i]
                                   * w.ConvW[layer][wBase + i * 3];
                    }
                    y[t * Channels + c] = sum;
                }
            for (var t = 0; t < length; t++)
            {
                var mean = 0.0;
                for (var c = 0; c < Channels; c++) mean += y[t * Channels + c];
                mean /= Channels;
                var variance = 0.0;
                for (var c = 0; c < Channels; c++)
                {
                    var diff = y[t * Channels + c] - mean;
                    variance += diff * diff;
                }
                var inv = 1.0 / Math.Sqrt(variance / Channels + 1e-5);
                for (var c = 0; c < Channels; c++)
                {
                    var normed = (y[t * Channels + c] - mean) * inv
                                 * w.NormW[layer][c] + w.NormB[layer][c];
                    x[t * Channels + c] += (float)Gelu(normed);
                }
            }
        }
        var logits = new float[length * Tags];
        for (var t = 0; t < length; t++)
            for (var tag = 0; tag < Tags; tag++)
            {
                var sum = w.HeadB[tag];
                for (var c = 0; c < Channels; c++)
                    sum += x[t * Channels + c] * w.HeadW[c * Tags + tag];
                logits[t * Tags + tag] = sum;
            }
        return logits;
    }

    private static double Gelu(double v) =>
        0.5 * v * (1 + Math.Tanh(Math.Sqrt(2 / Math.PI)
                                   * (v + 0.044715 * v * v * v)));

    public static int[] Viterbi(float[] logits, int length)
    {
        var delta = new double[Tags];
        var back = new int[length, Tags];
        for (var tag = 0; tag < Tags; tag++) delta[tag] = logits[tag];
        for (var t = 1; t < length; t++)
        {
            var next = new double[Tags];
            for (var tag = 0; tag < Tags; tag++)
            {
                var best = double.NegativeInfinity;
                var arg = 0;
                for (var prev = 0; prev < Tags; prev++)
                    if (delta[prev] > best) { best = delta[prev]; arg = prev; }
                next[tag] = best + logits[t * Tags + tag];
                back[t, tag] = arg;
            }
            delta = next;
        }
        var path = new int[length];
        path[^1] = Array.IndexOf(delta, delta.Max());
        for (var t = length - 1; t > 0; t--) path[t - 1] = back[t, path[t]];
        return path;
    }
}
