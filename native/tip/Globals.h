// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Meltype Contributors
//
// stub (MeltypeTip.dll) の定義と、stub と impl (MeltypeTipImpl.dll・Rust) の ABI。
// impl と共有する値 (CLSID・ABI) は impl\src\tip\guids.rs にもあるので、変えたら両方を変える。

#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <msctf.h>
#include <ctffunc.h>
#include <olectl.h>
#include <string>
#include <vector>

namespace meltype {

// テキストサービスの CLSID (COM のクラス)
// {6738AEEA-07D1-4F9D-891D-85013C30C4FD}
inline constexpr CLSID CLSID_TextService = {0x6738aeea, 0x07d1, 0x4f9d, {0x89, 0x1d, 0x85, 0x01, 0x3c, 0x30, 0xc4, 0xfd}};

// 日本語のキーボードとしてのプロファイル
// {FB907D45-0905-481F-A45A-F155837DBC1B}
inline constexpr GUID GUID_Profile = {0xfb907d45, 0x0905, 0x481f, {0xa4, 0x5a, 0xf1, 0x55, 0x83, 0x7d, 0xbc, 0x1b}};

inline constexpr LANGID kLangId = MAKELANGID(LANG_JAPANESE, SUBLANG_JAPANESE_JAPAN);
inline constexpr wchar_t kDisplayName[] = L"MeltypeJaen";

extern HINSTANCE g_module;

// ---- stub (MeltypeTip.dll) と impl (MeltypeTipImpl.dll) の ABI ----
// プロセスに残った古い stub が、新しい impl をロードする。
// stub は、impl の MeltypeTipAbi が自分の kStubImplAbi と一致したときだけ MeltypeTipCreate を呼ぶ。一致しなければ、プロセスを再起動するまで、そのプロセスの impl は差し替わらない

// MeltypeTipCreateFn・kStubImplStale を変更したら上げる
inline constexpr UINT kStubImplAbi = 1;

// impl がエクスポートする関数 MeltypeTipAbi。impl の kStubImplAbi を返す。どの版の stub からも呼ぶので、シグネチャを変更しない
using MeltypeTipAbiFn = UINT(STDAPICALLTYPE*)();

// impl がエクスポートする関数 MeltypeTipCreate。stub: kStubImplStale の送信先のウィンドウ
using MeltypeTipCreateFn = HRESULT(STDAPICALLTYPE*)(HWND stub, ITfTextInputProcessorEx** service);

// impl が stub のウィンドウに PostMessage する: Meltype.exe が {"stale":true} を返した
inline constexpr UINT kStubImplStale = WM_APP + 1;

// デバッグ用のログ (%LOCALAPPDATA%\MeltypeJaen\tip.log、MELTYPEJAEN_TIP_LOG=1 のときだけ)
void TipLog(const wchar_t* format, ...);

}  // namespace meltype
