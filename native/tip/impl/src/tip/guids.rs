// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Meltype Contributors

//! stub (C++) と共有する値。stub の native/tip/Globals.h と同じ値にする (別の言語なので、片方を変えたらもう片方も変える)。

use windows::Win32::UI::WindowsAndMessaging::WM_APP;
use windows::core::GUID;

/// テキストサービスの CLSID {6738AEEA-07D1-4F9D-891D-85013C30C4FD}
pub const CLSID_TEXT_SERVICE: GUID = GUID::from_u128(0x6738aeea_07d1_4f9d_891d_85013c30c4fd);

/// stub と impl の ABI の版 (kStubImplAbi)。MeltypeTipCreate のシグネチャ・STUB_IMPL_STALE を変えたら上げる
pub const STUB_IMPL_ABI: u32 = 1;

/// impl が stub のウィンドウに PostMessage する (kStubImplStale): Meltype.exe が {"stale":true} を返した
pub const STUB_IMPL_STALE: u32 = WM_APP + 1;
