"""Automatic film border detector and crop calculator for Lightroom Classic.

Detects the inner photographic frame surrounded by a dark film rebate/border,
estimates the frame tilt angle across all four edges, and computes normalized
crop parameters that leave equal-width film borders on all four sides.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


def _sample_edge_points(
    gray: np.ndarray,
    side: str,
    dark_thresh: float,
    max_scan_frac: float = 0.42,
    num_slices: int = 96,
    strict: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sample candidate inner-border transition points along one side.

    Returns (u_coords, s_coords, strengths) where u is coordinate along the
    edge (x for top/bottom, y for left/right) and s is inward distance from
    the outer image boundary in pixels.
    """
    h, w = gray.shape
    if side in ("top", "bottom"):
        length, depth = w, h
    else:
        length, depth = h, w

    max_s = max(12, int(depth * max_scan_frac))
    u_positions = np.linspace(length * 0.08, length * 0.92, num_slices)
    half_band = max(1, int(length * 0.006))

    u_list: list[float] = []
    s_list: list[float] = []
    strength_list: list[float] = []

    lookahead = max(8, int(depth * 0.02))

    for u_f in u_positions:
        u = int(round(u_f))
        u0 = max(0, u - half_band)
        u1 = min(length, u + half_band + 1)

        if side == "top":
            prof = gray[:max_s, u0:u1].mean(axis=1)
        elif side == "bottom":
            prof = gray[h - max_s : h, u0:u1][::-1, :].mean(axis=1)
        elif side == "left":
            prof = gray[u0:u1, :max_s].mean(axis=0)
        else:  # right
            prof = gray[u0:u1, w - max_s : w][:, ::-1].mean(axis=0)

        # Smooth 1D profile slightly to suppress film grain spikes
        if len(prof) >= 3:
            prof_s = np.convolve(prof, [0.25, 0.5, 0.25], mode="same")
        else:
            prof_s = prof

        is_dark = prof_s <= dark_thresh
        # Find transitions from dark rebate to sustained photo interior.
        # Requiring a sustained interior window rejects thin bright film markings /
        # frame numbers / light leaks sitting inside the black rebate.
        best_s = None
        best_grad = 0.0
        sustain_win = max(12, int(depth * 0.04))

        dark_run = 0
        for s in range(1, max_s - lookahead):
            if is_dark[s - 1]:
                dark_run += 1
            else:
                if prof_s[s - 1] > dark_thresh + 6.0:
                    dark_run = 0

            if not is_dark[s] and dark_run >= 2:
                ahead = prof_s[s : s + lookahead]
                win_end = min(max_s, s + sustain_win)
                sustained = prof_s[s:win_end]
                bright_frac = float(np.mean(sustained > dark_thresh))
                behind = prof_s[max(0, s - min(dark_run, 6)) : s]
                min_b_frac = 0.55 if strict else 0.42
                min_mean_d = 4.0 if strict else 2.0
                min_max_d = 10.0 if strict else 5.0
                if (
                    bright_frac >= min_b_frac
                    and float(ahead.mean()) > dark_thresh + min_mean_d
                    and float(ahead.max()) > dark_thresh + min_max_d
                ):
                    grad = float(ahead[:4].mean() - behind.mean())
                    # Refine edge position to the physical steepest dark->bright step
                    # on the raw profile so dark photo edges aren't shifted inward.
                    lo = max(1, s - 3)
                    hi = min(len(prof) - 2, s + 3)
                    if hi > lo:
                        diffs = np.maximum(0.0, prof[lo + 1 : hi + 2] - prof[lo - 1 : hi])
                        peak_rel = int(np.argmax(diffs))
                        peak_idx = lo + peak_rel
                        # Sub-pixel parabolic/weighted centroid around peak
                        k0 = max(1, peak_idx - 1)
                        k1 = min(len(prof) - 2, peak_idx + 1)
                        w_sub = np.maximum(0.0, prof[k0 + 1 : k1 + 2] - prof[k0 - 1 : k1])
                        if float(w_sub.sum()) > 1e-3:
                            ks = np.arange(k0, k1 + 1, dtype=np.float64)
                            best_s = float(np.sum(ks * w_sub) / np.sum(w_sub))
                        else:
                            best_s = float(peak_idx)
                    else:
                        best_s = float(s)
                    best_grad = max(1.0, grad)
                    break

        if best_s is not None:
            u_list.append(float(u_f))
            s_list.append(float(best_s))
            strength_list.append(best_grad)

    return (
        np.array(u_list, dtype=np.float64),
        np.array(s_list, dtype=np.float64),
        np.array(strength_list, dtype=np.float64),
    )


def _ransac_line(
    u: np.ndarray,
    s: np.ndarray,
    max_slope: float,
    tol_px: float = 2.5,
    rng_seed: int = 42,
) -> tuple[float, float, np.ndarray]:
    """Fit s = slope * u + intercept robustly via deterministic pair sampling."""
    n = len(u)
    if n < 2:
        val = float(np.median(s)) if n == 1 else 0.0
        return 0.0, val, np.ones(n, dtype=bool)

    best_inliers = np.zeros(n, dtype=bool)
    best_count = -1
    best_score = float("inf")

    # Deterministic stride pairs to avoid randomness & stay fast
    step = max(1, n // 24)
    idx = np.arange(0, n, step)
    for i_idx in range(len(idx)):
        i = idx[i_idx]
        for j_idx in range(i_idx + 1, len(idx)):
            j = idx[j_idx]
            du = u[j] - u[i]
            if abs(du) < 1e-3:
                continue
            slope = (s[j] - s[i]) / du
            if abs(slope) > max_slope:
                continue
            intercept = s[i] - slope * u[i]
            res = np.abs(s - (slope * u + intercept))
            inliers = res <= tol_px
            count = int(inliers.sum())
            # Prefer more inliers, tie-break by tighter fit and slightly smaller s (outermost)
            score = float(res[inliers].mean()) if count > 0 else float("inf")
            if count > best_count or (count == best_count and score < best_score):
                best_count = count
                best_score = score
                best_inliers = inliers

    if best_count >= 2:
        ui = u[best_inliers]
        si = s[best_inliers]
        slope, intercept = np.polyfit(ui, si, 1)
        if abs(slope) > max_slope:
            slope = float(np.clip(slope, -max_slope, max_slope))
            intercept = float(np.median(si - slope * ui))
        # Re-evaluate inliers after refit
        res = np.abs(s - (slope * u + intercept))
        best_inliers = res <= tol_px
        return float(slope), float(intercept), best_inliers

    return 0.0, float(np.median(s)), np.ones(n, dtype=bool)


def _fit_offset_fixed_slope(
    u: np.ndarray,
    s: np.ndarray,
    slope: float,
    tol_px: float = 2.5,
) -> tuple[float, int]:
    """Given a known frame slope, find the best intercept with consensus."""
    if len(u) == 0:
        return 0.0, 0
    residuals = s - slope * u
    # Use 1D sliding window / median around densest cluster
    best_c = float(np.median(residuals))
    best_cnt = -1
    for c in residuals:
        cnt = int(np.sum(np.abs(residuals - c) <= tol_px))
        if cnt > best_cnt:
            best_cnt = cnt
            best_c = float(c)
    inliers = residuals[np.abs(residuals - best_c) <= tol_px]
    return float(np.median(inliers)), int(len(inliers))


def _estimate_film_base(raw_gray: np.ndarray) -> float:
    """Estimate clear film base level (0..255) from outer rebate region of a B&W negative."""
    h, w = raw_gray.shape
    bw_h = max(8, int(h * 0.30))
    bw_w = max(8, int(w * 0.30))
    outer = np.concatenate(
        [
            raw_gray[:bw_h, :].ravel(),
            raw_gray[h - bw_h :, :].ravel(),
            raw_gray[:, :bw_w].ravel(),
            raw_gray[:, w - bw_w :].ravel(),
        ]
    )
    # Exclude black film holder (< 75) and clipped pure backlight (> 251)
    valid = outer[(outer >= 75.0) & (outer <= 251.0)]
    if len(valid) >= 100:
        return float(np.percentile(valid, 92))
    return float(np.percentile(raw_gray, 98.5))


def _is_likely_negative(raw_gray: np.ndarray) -> bool:
    """Heuristic check whether raw_gray is an uninverted negative."""
    h, w = raw_gray.shape
    # 1) Direct bright, relatively uniform film rebate on BOTH opposing outer 1% strips
    #    (avoids false positives on positive landscapes with white sky along one edge).
    edge = max(2, min(10, int(min(h, w) * 0.01)))
    x0, x1 = int(w * 0.25), int(w * 0.75)
    y0, y1 = int(h * 0.25), int(h * 0.75)
    t_strip = raw_gray[:edge, x0:x1]
    b_strip = raw_gray[h - edge :, x0:x1]
    l_strip = raw_gray[y0:y1, :edge]
    r_strip = raw_gray[y0:y1, w - edge :]

    top_med, top_std = float(np.median(t_strip)), float(np.std(t_strip))
    bot_med, bot_std = float(np.median(b_strip)), float(np.std(b_strip))
    left_med, left_std = float(np.median(l_strip)), float(np.std(l_strip))
    right_med, right_std = float(np.median(r_strip)), float(np.std(r_strip))

    if min(top_med, bot_med) > 125.0 and min(top_std, bot_std) < 25.0:
        return True
    if min(left_med, right_med) > 125.0 and min(left_std, right_std) < 25.0:
        return True

    # 2) Scan wrapped by a thin black holder on all 4 sides: look for a flat
    #    bright film-rebate plateau (> 130, low std) in the outer 22% of >= 3 sides.
    max_y = max(10, int(h * 0.22))
    max_x = max(10, int(w * 0.22))
    bands = [
        raw_gray[:max_y, x0:x1],
        raw_gray[h - max_y :, x0:x1],
        raw_gray[y0:y1, :max_x].T,
        raw_gray[y0:y1, w - max_x :].T,
    ]
    bright_flat_sides = 0
    for band in bands:
        row_meds = np.median(band, axis=1)
        row_stds = np.std(band, axis=1)
        flat_bright = (row_meds > 130.0) & (row_stds < 12.0)
        if int(np.sum(flat_bright)) >= 4:
            bright_flat_sides += 1
    return bright_flat_sides >= 3


def _build_bw_tone_curve(
    raw_gray: np.ndarray,
    det: dict[str, Any],
    film_base: float,
    contrast_mode: str = "natural",
    brightness_offset: float = 0.0,
) -> list[int]:
    """Compute a 7-point inverted ToneCurvePV2012 [x0, y0, ...] from inner frame pixels."""
    w, h = int(det["width"]), int(det["height"])
    gh, gw = raw_gray.shape
    sx = gw / float(w)
    sy = gh / float(h)

    # Sample strictly inside the detected frame (shrunk 5% inward) to exclude border
    x0 = int(np.clip((det["cx"] - det["frame_w"] * 0.45) * sx, 0, gw - 2))
    x1 = int(np.clip((det["cx"] + det["frame_w"] * 0.45) * sx, x0 + 1, gw))
    y0 = int(np.clip((det["cy"] - det["frame_h"] * 0.45) * sy, 0, gh - 2))
    y1 = int(np.clip((det["cy"] + det["frame_h"] * 0.45) * sy, y0 + 1, gh))

    inner = raw_gray[y0:y1, x0:x1]
    neg_white = float(np.percentile(inner, 0.4))
    neg_black = max(float(np.percentile(inner, 99.6)), film_base)
    # Keep small safety gap so pure film base maps cleanly to black
    neg_black = max(neg_white + 30.0, min(253.0, neg_black - 1.5))
    neg_white = max(2.0, min(neg_black - 30.0, neg_white - 2.0))

    # Auto-exposure gamma so negative median maps near balanced positive midtone
    neg_mid = float(np.percentile(inner, 50))
    t_mid = float(np.clip((neg_black - neg_mid) / (neg_black - neg_white), 0.12, 0.88))
    target_mid = float(np.clip(0.50 + brightness_offset / 120.0, 0.28, 0.72))
    gamma = float(np.clip(math.log(target_mid) / math.log(t_mid), 0.55, 1.65))

    s_strength = {"soft": 0.12, "natural": 0.30, "punchy": 0.52}.get(contrast_mode, 0.30)

    def eval_positive_y(x_in: float) -> int:
        # Linear inversion inside [neg_white .. neg_black] -> [1 .. 0]
        if x_in <= neg_white:
            u = 1.0
        elif x_in >= neg_black:
            u = 0.0
        else:
            u = (neg_black - x_in) / (neg_black - neg_white)
            u = u ** gamma
            # Smooth film S-curve blend
            s_curve = u * u * (3.0 - 2.0 * u)
            u = (1.0 - s_strength) * u + s_strength * s_curve
        return int(round(float(np.clip(u * 255.0, 0.0, 255.0))))

    # Build 7 strictly increasing x-coordinates spanning [0, neg_white..neg_black, 255]
    x_pts = [0]
    for frac in (0.12, 0.32, 0.50, 0.68, 0.88):
        xv = int(round(neg_white + frac * (neg_black - neg_white)))
        xv = max(x_pts[-1] + 6, min(248, xv))
        x_pts.append(xv)
    # Anchor film_base / black point cleanly to 0 before 255
    x_black = max(x_pts[-1] + 4, min(252, int(round(neg_black))))
    if x_black < 252:
        x_pts.append(x_black)
    x_pts.append(255)

    # Deduplicate/guarantee strictly increasing x and non-increasing y
    curve: list[int] = []
    prev_y = 255
    for idx, xv in enumerate(x_pts):
        if idx == 0:
            yv = 255
        elif xv >= x_black:
            yv = 0
        else:
            yv = min(prev_y, eval_positive_y(float(xv)))
        prev_y = yv
        curve.extend([xv, yv])

    return curve


def detect_film_frame(
    img: Image.Image,
    max_angle_deg: float = 6.0,
    threshold_offset: float = 0.0,
    angle_source: str = "best",
    is_negative: bool = False,
    film_format: str = "auto",
    border_model_path: str | None = None,
    use_ai_border: bool = True,
) -> dict[str, Any]:
    """Detect the inner photographic rectangle and tilt angle in visual coordinates."""
    ai_pred = _predict_border_ai(img, border_model_path) if use_ai_border else None
    gray_img = img.convert("L")
    w_orig, h_orig = gray_img.size

    # Work at <= 1400px max side for speed & consistent scale
    max_dim = max(w_orig, h_orig)
    scale = 1.0
    if max_dim > 1400:
        scale = 1400.0 / max_dim
        work_img = gray_img.resize(
            (max(32, int(round(w_orig * scale))), max(32, int(round(h_orig * scale)))),
            Image.Resampling.BILINEAR,
        )
    else:
        work_img = gray_img

    raw_gray = np.asarray(work_img, dtype=np.float32)
    h, w = raw_gray.shape
    film_base = 255.0

    if is_negative:
        film_base = _estimate_film_base(raw_gray)
        center_tmp = raw_gray[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
        neg_dense = float(np.percentile(center_tmp, 0.5))
        span = max(35.0, film_base - neg_dense)
        gray = np.clip((film_base - raw_gray) / span * 255.0, 0.0, 255.0).astype(np.float32)
        dark_pixels = gray[gray <= 45.0]
        black_floor = float(np.percentile(dark_pixels, 20)) if len(dark_pixels) >= 50 else 0.0
    else:
        gray = raw_gray
        strip = max(4, int(min(h, w) * 0.10))
        outer_samples = np.concatenate(
            [
                gray[:strip, :].ravel(),
                gray[h - strip :, :].ravel(),
                gray[:, :strip].ravel(),
                gray[:, w - strip :].ravel(),
            ]
        )
        black_floor = float(np.percentile(outer_samples, 5))

    center_patch = gray[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
    p50_in = float(np.percentile(center_patch, 50))
    p85_in = float(np.percentile(center_patch, 85))
    ref_bright = max(p50_in, p85_in * 0.7)

    dark_thresh = black_floor + float(np.clip(0.14 * max(20.0, ref_bright - black_floor), 12.0, 38.0))
    dark_thresh = float(np.clip(dark_thresh + threshold_offset, 5.0, 120.0))

    max_slope = math.tan(math.radians(max_angle_deg))
    tol_px = max(2.2, min(h, w) * 0.004)

    # Local outer border floor per side to handle lifted/matte black film borders on some edges
    side_edge_d = max(4, min(14, int(min(h, w) * 0.012)))
    side_strips = {
        "top": gray[:side_edge_d, int(w * 0.15) : int(w * 0.85)],
        "bottom": gray[h - side_edge_d :, int(w * 0.15) : int(w * 0.85)],
        "left": gray[int(h * 0.15) : int(h * 0.85), :side_edge_d],
        "right": gray[int(h * 0.15) : int(h * 0.85), w - side_edge_d :],
    }

    # Sample all 4 sides and fit independent RANSAC lines
    sides_data: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, float, float, np.ndarray]] = {}
    side_candidates: dict[str, dict[str, float]] = {}

    for side in ("top", "bottom", "left", "right"):
        u, s, strengths = _sample_edge_points(gray, side, dark_thresh)
        slope, intercept, inliers = _ransac_line(u, s, max_slope=max_slope, tol_px=tol_px)
        inlier_count = int(inliers.sum())

        # Sensitive low-contrast / glint fallback for dark low-key frames with partial highlights along edges
        if inlier_count < 22:
            low_thresh = max(4.0, black_floor + max(6.0, 0.45 * (dark_thresh - black_floor)))
            if low_thresh < dark_thresh - 2.0:
                u2, s2, st2 = _sample_edge_points(gray, side, low_thresh, strict=True)
                sl2, ic2, inl2 = _ransac_line(u2, s2, max_slope=max_slope, tol_px=tol_px)
                if int(inl2.sum()) > inlier_count:
                    u, s, strengths, slope, intercept, inliers = u2, s2, st2, sl2, ic2, inl2
                    inlier_count = int(inliers.sum())

        # Relaxed glint scan ("просветы" in 2-3 places on very dark scans)
        if inlier_count < 16:
            glint_thresh = max(6.0, min(dark_thresh, black_floor + 12.0))
            ug, sg, stg = _sample_edge_points(gray, side, glint_thresh, strict=False)
            slg, icg, inlg = _ransac_line(ug, sg, max_slope=max_slope, tol_px=tol_px)
            if int(inlg.sum()) > inlier_count:
                u, s, strengths, slope, intercept, inliers = ug, sg, stg, slg, icg, inlg
                inlier_count = int(inliers.sum())

        # Lifted-black matte border fallback when one side's outer border is >= dark_thresh (e.g. 34..65)
        if inlier_count < 30:
            st_px = side_strips[side]
            side_floor = float(np.percentile(st_px, 25))
            side_iqr = float(np.percentile(st_px, 75) - np.percentile(st_px, 15))
            if side_floor <= 72.0 and side_iqr <= 18.0:
                side_thresh = float(
                    np.clip(
                        side_floor + max(10.0, 0.14 * max(20.0, ref_bright - side_floor)) + threshold_offset,
                        dark_thresh + 3.0,
                        115.0,
                    )
                )
                if side_thresh > dark_thresh + 3.0:
                    u3, s3, st3 = _sample_edge_points(gray, side, side_thresh)
                    sl3, ic3, inl3 = _ransac_line(u3, s3, max_slope=max_slope, tol_px=tol_px)
                    inl3_cnt = int(inl3.sum())
                    # Accept lifted-threshold fit when it improves inliers and sits closer to perimeter
                    if inl3_cnt > inlier_count and (
                        inlier_count < 12
                        or float(np.median(s3[inl3])) <= float(np.median(s[inliers])) + 4.0
                    ):
                        u, s, strengths, slope, intercept, inliers = u3, s3, st3, sl3, ic3, inl3
                        inlier_count = inl3_cnt

        # Hybrid AI semantic corridor check: veto interior shadow jumps & re-scan outer rebate
        if ai_pred is not None:
            m_ai = float(ai_pred["margins"][side])
            depth_side = float(h if side in ("top", "bottom") else w)
            ai_px = m_ai * depth_side
            med_s_cv = float(np.median(s[inliers])) if inlier_count > 0 else depth_side * 0.5
            med_g_cv = float(np.median(strengths[inliers])) if inlier_count > 0 else 0.0
            res_cv = np.abs(s[inliers] - (slope * u[inliers] + intercept)) if inlier_count > 0 else np.array([99.0])
            rms_cv = float(np.sqrt(np.mean(res_cv * res_cv))) if len(res_cv) > 0 else 99.0
            rock_solid_holder = inlier_count >= 65 and med_g_cv >= 18.0 and rms_cv <= 1.25

            if (
                not rock_solid_holder
                and inlier_count > 0
                and med_s_cv > ai_px + max(10.0, depth_side * 0.04)
                and m_ai <= 0.12
            ):
                # Check AI semantic mask between AI edge and CV cut; if >=0.55 it's real scene content
                mask_256 = ai_pred["mask"]
                i0_m = max(0, int(round(m_ai * 256.0)) + 2)
                i1_m = min(255, int(round((med_s_cv / max(1.0, depth_side)) * 256.0)) - 2)
                c_lo, c_hi = int(256 * 0.2), int(256 * 0.8)
                if i1_m > i0_m:
                    if side == "top":
                        patch_m = mask_256[i0_m:i1_m, c_lo:c_hi]
                    elif side == "bottom":
                        patch_m = mask_256[256 - i1_m : 256 - i0_m, c_lo:c_hi]
                    elif side == "left":
                        patch_m = mask_256[c_lo:c_hi, i0_m:i1_m]
                    else:
                        patch_m = mask_256[c_lo:c_hi, 256 - i1_m : 256 - i0_m]
                    interior_prob = float(np.mean(patch_m)) if patch_m.size > 0 else 0.0
                else:
                    interior_prob = 0.0

                if interior_prob >= 0.55:
                    corridor_frac = min(0.42, max(0.045, m_ai + 0.035))
                    corr_thresh = max(6.0, min(dark_thresh, black_floor + 14.0))
                    uc, sc, stc = _sample_edge_points(
                        gray, side, corr_thresh, max_scan_frac=corridor_frac, strict=False
                    )
                    slc, icc, inlc = _ransac_line(uc, sc, max_slope=max_slope, tol_px=tol_px)
                    if int(inlc.sum()) >= 10:
                        u, s, strengths, slope, intercept, inliers = uc, sc, stc, slc, icc, inlc
                        inlier_count = int(inliers.sum())
                    else:
                        # Suppress false deep cut so symmetry/AI perimeter restores it cleanly
                        u = np.array([], dtype=np.float64)
                        s = np.array([], dtype=np.float64)
                        strengths = np.array([], dtype=np.float64)
                        slope, intercept = 0.0, 0.0
                        inliers = np.zeros(0, dtype=bool)
                        inlier_count = 0

        sides_data[side] = (u, s, strengths, slope, intercept, inliers)
        if inlier_count >= 8:
            # Convert each side's slope into clockwise frame tilt angle (degrees):
            # - top: s = y, u = x => dy/dx = slope => tilt = +atan(slope)
            # - bottom: s = h - 1 - y, u = x => dy/dx = -slope => tilt = +atan(-slope)
            # - left: s = x, u = y => dx/dy = slope; CW tilt moves top-left right and
            #   bottom-left left, so dx/dy = -tan(tilt) => tilt = +atan(-slope)
            # - right: s = w - 1 - x, u = y => dx/dy = -slope => tilt = +atan(slope)
            if side == "top":
                ang = math.degrees(math.atan(slope))
            elif side == "bottom":
                ang = math.degrees(math.atan(-slope))
            elif side == "left":
                ang = math.degrees(math.atan(-slope))
            else:  # right
                ang = math.degrees(math.atan(slope))

            edge_len = float(w if side in ("top", "bottom") else h)
            res_in = np.abs(s[inliers] - (slope * u[inliers] + intercept))
            rms_px = float(np.sqrt(np.mean(res_in * res_in))) if len(res_in) > 0 else tol_px
            med_grad = float(np.median(strengths[inliers])) if len(strengths[inliers]) > 0 else 1.0
            inlier_frac = float(inlier_count) / max(1.0, float(len(u)))
            # Single-edge quality score: favors high straightness coverage, crisp border
            # contrast, low residual jitter, and longer edge baseline.
            quality_score = (
                (inlier_frac ** 1.5)
                * math.sqrt(max(1.0, med_grad))
                * (1.0 / (0.5 + rms_px))
                * math.sqrt(edge_len)
            )
            side_candidates[side] = {
                "angle_deg": ang,
                "score": quality_score,
                "inliers": float(inlier_count),
                "rms_px": rms_px,
                "med_grad": med_grad,
            }

    chosen_side = "none"
    if angle_source in side_candidates:
        chosen_side = angle_source
        frame_tilt_deg = float(side_candidates[angle_source]["angle_deg"])
    elif side_candidates:
        # Pick the single side with the clearest, straightest border edge
        strong = {k: v for k, v in side_candidates.items() if v["inliers"] >= 10}
        pool = strong if strong else side_candidates
        chosen_side = max(pool, key=lambda k: pool[k]["score"])
        frame_tilt_deg = float(pool[chosen_side]["angle_deg"])
    else:
        frame_tilt_deg = 0.0

    # Refit each edge with the shared perpendicular frame tilt angle
    tan_t = math.tan(math.radians(frame_tilt_deg))
    c_top, n_top = _fit_offset_fixed_slope(sides_data["top"][0], sides_data["top"][1], tan_t, tol_px)
    c_bot, n_bot = _fit_offset_fixed_slope(sides_data["bottom"][0], sides_data["bottom"][1], -tan_t, tol_px)
    c_left, n_left = _fit_offset_fixed_slope(sides_data["left"][0], sides_data["left"][1], -tan_t, tol_px)
    c_right, n_right = _fit_offset_fixed_slope(sides_data["right"][0], sides_data["right"][1], tan_t, tol_px)

    # Convert line equations in work pixels to center & dimensions of rotated inner frame
    # Top line:    y = tan_t * x + c_top
    # Bottom line: h - 1 - y = -tan_t * x + c_bot  => y = tan_t * x + (h - 1 - c_bot)
    # Left line:   x = -tan_t * y + c_left
    # Right line:  w - 1 - x = tan_t * y + c_right => x = -tan_t * y + (w - 1 - c_right)
    cos_t = math.cos(math.radians(frame_tilt_deg))

    y_top_0 = c_top
    y_bot_0 = (h - 1.0) - c_bot
    x_left_0 = c_left
    x_right_0 = (w - 1.0) - c_right

    sc_top = side_candidates.get("top", {}).get("score", 0.0)
    sc_bot = side_candidates.get("bottom", {}).get("score", 0.0)
    sc_left = side_candidates.get("left", {}).get("score", 0.0)
    sc_right = side_candidates.get("right", {}).get("score", 0.0)
    scores_map = {"top": sc_top, "bottom": sc_bot, "left": sc_left, "right": sc_right}
    inliers_map = {"top": n_top, "bottom": n_bot, "left": n_left, "right": n_right}

    # Mid-edge coordinates (accounts for tilted frame center at w/2 or h/2)
    mid_x = 0.5 * (w - 1.0)
    mid_y = 0.5 * (h - 1.0)
    y_top_mid = y_top_0 + tan_t * mid_x
    y_bot_mid = y_bot_0 + tan_t * mid_x
    x_left_mid = x_left_0 - tan_t * mid_y
    x_right_mid = x_right_0 - tan_t * mid_y

    margins_map = {
        "top": y_top_mid / max(1.0, float(h)),
        "bottom": ((h - 1.0) - y_bot_mid) / max(1.0, float(h)),
        "left": x_left_mid / max(1.0, float(w)),
        "right": ((w - 1.0) - x_right_mid) / max(1.0, float(w)),
    }

    strong_sides = {
        k: (inliers_map[k] >= 24 and scores_map[k] >= 25.0)
        for k in ("top", "bottom", "left", "right")
    }
    # Glint rescue for dark low-key photos: if no side reached full score>=25, promote
    # sides that have clean near-perimeter collinear glints when outer strips are dark rebate.
    outer_dark_cnt = sum(
        1
        for st_p in side_strips.values()
        if float(np.median(st_p)) <= 50.0 and float(np.std(st_p)) <= 22.0
    )
    if not any(strong_sides.values()) and outer_dark_cnt >= 2:
        glint_sides = {
            k: (
                inliers_map[k] >= 12
                and scores_map[k] >= 4.0
                and side_candidates.get(k, {}).get("rms_px", 99.0) <= 2.3
                and margins_map[k] <= 0.08
            )
            for k in ("top", "bottom", "left", "right")
        }
        if sum(1 for v in glint_sides.values() if v) >= 2 or (
            outer_dark_cnt >= 3 and any(inliers_map[k] >= 20 and glint_sides[k] for k in glint_sides)
        ):
            strong_sides = glint_sides

    strong_perimeter = [
        k for k in ("top", "bottom", "left", "right")
        if strong_sides[k] and margins_map[k] <= 0.055
    ]

    # Mark implausible deep shadow jumps as weak so symmetry / known format proportions restore them
    img_aspect = max(w_orig, h_orig) / max(1.0, float(min(w_orig, h_orig)))
    use_detected = dict(strong_sides)
    if img_aspect <= 1.12 and strong_perimeter:
        max_p_sc = max(scores_map[s] for s in strong_perimeter)
        for k in ("top", "bottom", "left", "right"):
            if (
                not strong_sides[k]
                or (margins_map[k] > 0.085 and scores_map[k] < 0.45 * max_p_sc)
                or (len(strong_perimeter) >= 2 and margins_map[k] > 0.12)
            ):
                use_detected[k] = False
    elif len(strong_perimeter) >= 2:
        max_p_sc = max(scores_map[s] for s in strong_perimeter)
        opp_map = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}
        for k in ("top", "bottom", "left", "right"):
            if (
                margins_map[k] > 0.09
                and opp_map[k] in strong_perimeter
                and (scores_map[k] < 45.0 or scores_map[k] < 0.55 * max_p_sc)
            ):
                use_detected[k] = False

    # Decide target frame geometry ("120" -> 1:1 square, "35mm" -> 3:2 / 2:3)
    raw_h_det = max(10.0, (y_bot_mid - y_top_mid) * cos_t)
    raw_w_det = max(10.0, (x_right_mid - x_left_mid) * cos_t)
    det_aspect = max(raw_w_det, raw_h_det) / max(1.0, min(raw_w_det, raw_h_det))

    if film_format in ("120", "35mm"):
        target_fmt = film_format
    elif img_aspect <= 1.12:
        target_fmt = "120"
    elif (
        (use_detected["top"] or use_detected["bottom"])
        and (use_detected["left"] or use_detected["right"])
        and (
            (use_detected["top"] and use_detected["bottom"] and use_detected["left"] and use_detected["right"] and det_aspect <= 1.18)
            or (w >= h and max(margins_map["left"] if use_detected["left"] else 0.0, margins_map["right"] if use_detected["right"] else 0.0) >= 0.11)
            or (h > w and max(margins_map["top"] if use_detected["top"] else 0.0, margins_map["bottom"] if use_detected["bottom"] else 0.0) >= 0.11)
        )
    ):
        # Either detected square or wide side-holder margin on a DSLR scan -> 120 1:1
        target_fmt = "120"
    else:
        target_fmt = "35mm"

    # Reconstruct weak/missing edges when at least 1 strong edge was found:
    # 1) Mirror strong border to opposite weak side
    # 2) Use known 1:1 (120) or 3:2 (35mm) frame proportions across axes
    if any(use_detected.values()) and not all(use_detected.values()):
        h_known = use_detected["top"] and use_detected["bottom"]
        w_known = use_detected["left"] and use_detected["right"]

        # Step A: mirror single strong edge on each axis where only 1 edge was found
        if use_detected["top"] and not use_detected["bottom"]:
            y_bot_mid = (h - 1.0) - y_top_mid
        elif use_detected["bottom"] and not use_detected["top"]:
            y_top_mid = (h - 1.0) - y_bot_mid

        if use_detected["left"] and not use_detected["right"]:
            x_right_mid = (w - 1.0) - x_left_mid
        elif use_detected["right"] and not use_detected["left"]:
            x_left_mid = (w - 1.0) - x_right_mid

        # Step B: apply known aspect geometry for 120 (1:1) or 35mm (3:2)
        if target_fmt == "120":
            if h_known and not w_known:
                sq_span = max(10.0, y_bot_mid - y_top_mid)
                if use_detected["left"]:
                    x_right_mid = min(w - 1.0, x_left_mid + sq_span)
                elif use_detected["right"]:
                    x_left_mid = max(0.0, x_right_mid - sq_span)
                else:
                    x_left_mid = max(0.0, 0.5 * ((w - 1.0) - sq_span))
                    x_right_mid = min(w - 1.0, x_left_mid + sq_span)
            elif w_known and not h_known:
                sq_span = max(10.0, x_right_mid - x_left_mid)
                if use_detected["top"]:
                    y_bot_mid = min(h - 1.0, y_top_mid + sq_span)
                elif use_detected["bottom"]:
                    y_top_mid = max(0.0, y_bot_mid - sq_span)
                else:
                    y_top_mid = max(0.0, 0.5 * ((h - 1.0) - sq_span))
                    y_bot_mid = min(h - 1.0, y_top_mid + sq_span)
            elif not h_known and not w_known:
                has_v = use_detected["top"] or use_detected["bottom"]
                has_u = use_detected["left"] or use_detected["right"]
                if has_v and not has_u:
                    sq_span = min(w - 1.0, max(10.0, y_bot_mid - y_top_mid))
                    x_left_mid = max(0.0, 0.5 * ((w - 1.0) - sq_span))
                    x_right_mid = min(w - 1.0, x_left_mid + sq_span)
                elif has_u and not has_v:
                    sq_span = min(h - 1.0, max(10.0, x_right_mid - x_left_mid))
                    y_top_mid = max(0.0, 0.5 * ((h - 1.0) - sq_span))
                    y_bot_mid = min(h - 1.0, y_top_mid + sq_span)
                elif has_v and has_u and img_aspect > 1.12:
                    # 2 adjacent strong edges on a rectangular scan (e.g. top + left holder)
                    sq_v = max(10.0, y_bot_mid - y_top_mid)
                    sq_u = max(10.0, x_right_mid - x_left_mid)
                    # Anchor 1:1 from tighter outer edge's axis if holder differs
                    if w >= h:
                        if use_detected["left"]:
                            x_right_mid = min(w - 1.0, x_left_mid + sq_v)
                        else:
                            x_left_mid = max(0.0, x_right_mid - sq_v)
                    else:
                        if use_detected["top"]:
                            y_bot_mid = min(h - 1.0, y_top_mid + sq_u)
                        else:
                            y_top_mid = max(0.0, y_bot_mid - sq_u)
        else:
            # 35mm (3:2 landscape or 2:3 portrait matching scan orientation)
            w_over_h = 1.50 if w >= h else (1.0 / 1.50)
            if h_known and not w_known:
                exp_w = max(10.0, (y_bot_mid - y_top_mid) * w_over_h)
                if not use_detected["left"] and not use_detected["right"]:
                    exp_w = min(w - 1.0, exp_w)
                    x_left_mid = max(0.0, 0.5 * ((w - 1.0) - exp_w))
                    x_right_mid = min(w - 1.0, x_left_mid + exp_w)
                elif use_detected["right"] and margins_map["right"] > 0.055:
                    cand_left = x_right_mid - exp_w
                    if 0.0 <= cand_left < x_right_mid - 10.0:
                        x_left_mid = cand_left
                elif use_detected["left"] and margins_map["left"] > 0.055:
                    cand_right = x_left_mid + exp_w
                    if x_left_mid + 10.0 < cand_right <= w - 1.0:
                        x_right_mid = cand_right
            elif w_known and not h_known:
                exp_h = max(10.0, (x_right_mid - x_left_mid) / w_over_h)
                if not use_detected["top"] and not use_detected["bottom"]:
                    exp_h = min(h - 1.0, exp_h)
                    y_top_mid = max(0.0, 0.5 * ((h - 1.0) - exp_h))
                    y_bot_mid = min(h - 1.0, y_top_mid + exp_h)
                elif use_detected["bottom"] and margins_map["bottom"] > 0.055:
                    cand_top = y_bot_mid - exp_h
                    if 0.0 <= cand_top < y_bot_mid - 10.0:
                        y_top_mid = cand_top
                elif use_detected["top"] and margins_map["top"] > 0.055:
                    cand_bot = y_top_mid + exp_h
                    if y_top_mid + 10.0 < cand_bot <= h - 1.0:
                        y_bot_mid = cand_bot
            elif not h_known and not w_known:
                has_v = use_detected["top"] or use_detected["bottom"]
                has_u = use_detected["left"] or use_detected["right"]
                if has_v and not has_u:
                    exp_w = min(w - 1.0, max(10.0, (y_bot_mid - y_top_mid) * w_over_h))
                    x_left_mid = max(0.0, 0.5 * ((w - 1.0) - exp_w))
                    x_right_mid = min(w - 1.0, x_left_mid + exp_w)
                elif has_u and not has_v:
                    exp_h = min(h - 1.0, max(10.0, (x_right_mid - x_left_mid) / w_over_h))
                    y_top_mid = max(0.0, 0.5 * ((h - 1.0) - exp_h))
                    y_bot_mid = min(h - 1.0, y_top_mid + exp_h)

        # Convert reconstructed mid-edge positions back into line intercepts at x=0 / y=0
        y_top_0 = y_top_mid - tan_t * mid_x
        y_bot_0 = y_bot_mid - tan_t * mid_x
        x_left_0 = x_left_mid + tan_t * mid_y
        x_right_0 = x_right_mid + tan_t * mid_y

    # Safety normalization in case any reconstruction inverted bounds
    if y_bot_0 <= y_top_0 + 10.0:
        y_top_0 = max(0.0, y_top_0)
        y_bot_0 = min(h - 1.0, max(y_top_0 + 10.0, y_bot_0))
    if x_right_0 <= x_left_0 + 10.0:
        x_left_0 = max(0.0, x_left_0)
        x_right_0 = min(w - 1.0, max(x_left_0 + 10.0, x_right_0))

    # Midlines in unrotated image coordinates:
    # Vertical midpoint line: y = tan_t * x + 0.5 * (y_top_0 + y_bot_0)
    # Horizontal midpoint line: x = -tan_t * y + 0.5 * (x_left_0 + x_right_0)
    ym = 0.5 * (y_top_0 + y_bot_0)
    xm = 0.5 * (x_left_0 + x_right_0)
    denom = 1.0 + tan_t * tan_t
    cx_work = (xm - tan_t * ym) / denom
    cy_work = (tan_t * xm + ym) / denom

    # Perpendicular distance between parallel top/bottom and left/right lines:
    frame_h_work = max(10.0, (y_bot_0 - y_top_0) * cos_t)
    frame_w_work = max(10.0, (x_right_0 - x_left_0) * cos_t)

    # Convert back to original image pixels
    cx = cx_work / scale
    cy = cy_work / scale
    frame_w = frame_w_work / scale
    frame_h = frame_h_work / scale

    # Measure available clean dark rebate width along each tilted edge (bounded strictly
    # to the detected frame span [frame_start..frame_end] so outer 120 holders aren't sampled).
    x_span_lo = max(0.0, x_left_0 - tan_t * cy_work)
    x_span_hi = min(float(w - 1), x_right_0 - tan_t * cy_work)
    y_span_lo = max(0.0, y_top_0 + tan_t * cx_work)
    y_span_hi = min(float(h - 1), y_bot_0 + tan_t * cx_work)

    sprocket_ceil = min(247.0, film_base + 18.0) if is_negative else 999.0

    def _is_rebate_px(y_idx: int, x_idx: int) -> bool:
        if float(gray[y_idx, x_idx]) > rebate_limit:
            return False
        if is_negative and float(raw_gray[y_idx, x_idx]) > sprocket_ceil:
            return False
        return True

    def _avail_rebate(
        side_name: str, line_slope: float, line_offset: float, is_end: bool, u_lo: float, u_hi: float
    ) -> float:
        s_coords = []
        pad = max(4.0, (u_hi - u_lo) * 0.03)
        us = np.linspace(u_lo + pad, u_hi - pad, 32) if (u_hi - u_lo) > 2 * pad + 4 else np.array([(u_lo + u_hi) * 0.5])
        if side_name in ("top", "bottom"):
            for u_v in us:
                ui = int(np.clip(round(u_v), 0, w - 1))
                s0 = int(round(line_slope * ui + line_offset))
                if not is_end:
                    start_k = min(h - 1, max(0, s0 - 3))
                    cnt = 0
                    for k in range(start_k, -1, -1):
                        if _is_rebate_px(k, ui):
                            cnt += 1
                        else:
                            break
                    s_coords.append(cnt + 2 if cnt > 0 else 0)
                else:
                    start_k = min(h - 1, max(0, s0 + 3))
                    cnt = 0
                    for k in range(start_k, h):
                        if _is_rebate_px(k, ui):
                            cnt += 1
                        else:
                            break
                    s_coords.append(cnt + 2 if cnt > 0 else 0)
        else:
            for u_v in us:
                ui = int(np.clip(round(u_v), 0, h - 1))
                s0 = int(round(line_slope * ui + line_offset))
                if not is_end:
                    start_k = min(w - 1, max(0, s0 - 3))
                    cnt = 0
                    for k in range(start_k, -1, -1):
                        if _is_rebate_px(ui, k):
                            cnt += 1
                        else:
                            break
                    s_coords.append(cnt + 2 if cnt > 0 else 0)
                else:
                    start_k = min(w - 1, max(0, s0 + 3))
                    cnt = 0
                    for k in range(start_k, w):
                        if _is_rebate_px(ui, k):
                            cnt += 1
                        else:
                            break
                    s_coords.append(cnt + 2 if cnt > 0 else 0)
        if not s_coords:
            return 0.0
        raw_avail = float(np.percentile(s_coords, 5)) / scale
        return max(0.0, raw_avail - 1.5)

    rebate_limit = dark_thresh + 12.0
    border_top = max(0.0, _avail_rebate("top", tan_t, y_top_0, False, x_span_lo, x_span_hi) * cos_t)
    border_bot = max(0.0, _avail_rebate("bottom", tan_t, y_bot_0, True, x_span_lo, x_span_hi) * cos_t)
    border_left = max(0.0, _avail_rebate("left", -tan_t, x_left_0, False, y_span_lo, y_span_hi) * cos_t)
    border_right = max(0.0, _avail_rebate("right", -tan_t, x_right_0, True, y_span_lo, y_span_hi) * cos_t)

    total_inliers = n_top + n_bot + n_left + n_right
    confidence = min(1.0, total_inliers / (96.0 * 4.0 * 0.75))

    # Guard against full-bleed borderless photos being mistakenly cropped at internal shadows
    edge_px = max(2, min(8, int(min(h, w) * 0.01)))
    outer_strips = [
        gray[:edge_px, :],
        gray[h - edge_px :, :],
        gray[:, :edge_px],
        gray[:, w - edge_px :],
    ]
    dark_flat_sides = sum(
        1
        for st in outer_strips
        if float(np.median(st)) <= 65.0 and float(np.std(st)) <= 24.0
    )
    max_inliers = max(n_top, n_bot, n_left, n_right)
    best_score = max(sc_top, sc_bot, sc_left, sc_right)
    has_strong_anchor = (max_inliers >= 24 and best_score >= 25.0) or any(strong_sides.values())
    has_border = bool((is_negative or dark_flat_sides >= 2) and has_strong_anchor)

    if ai_pred is not None:
        p_b = float(ai_pred["p_border"])
        ai_perim_cnt = sum(1 for v in ai_pred["margins"].values() if 0.004 <= v <= 0.06)
        if not is_negative and p_b < 0.30 and max_inliers < 28:
            has_border = False
        elif not has_border and p_b >= 0.85 and (ai_perim_cnt >= 2 or any(strong_sides.values())):
            has_border = True
            if not any(use_detected.values()):
                # Seed frame perimeter from AI semantic edges + tilt so symmetry/crop work cleanly
                ai_m = ai_pred["margins"]
                frame_tilt_deg = float(np.clip(ai_pred["tilt_deg"], -max_angle_deg, max_angle_deg)) if abs(frame_tilt_deg) < 0.01 else frame_tilt_deg
                tan_t = math.tan(math.radians(frame_tilt_deg))
                cos_t = math.cos(math.radians(frame_tilt_deg))
                y_top_mid = ai_m["top"] * h
                y_bot_mid = (1.0 - ai_m["bottom"]) * h
                x_left_mid = ai_m["left"] * w
                x_right_mid = (1.0 - ai_m["right"]) * w
                mid_x = 0.5 * (w - 1.0)
                mid_y = 0.5 * (h - 1.0)
                y_top_0 = y_top_mid - tan_t * mid_x
                y_bot_0 = y_bot_mid - tan_t * mid_x
                x_left_0 = x_left_mid + tan_t * mid_y
                x_right_0 = x_right_mid + tan_t * mid_y
                ym = 0.5 * (y_top_0 + y_bot_0)
                xm = 0.5 * (x_left_0 + x_right_0)
                denom = 1.0 + tan_t * tan_t
                cx_work = (xm - tan_t * ym) / denom
                cy_work = (tan_t * xm + ym) / denom
                frame_h_work = max(10.0, (y_bot_0 - y_top_0) * cos_t)
                frame_w_work = max(10.0, (x_right_0 - x_left_0) * cos_t)
                cx = cx_work / scale
                cy = cy_work / scale
                frame_w = frame_w_work / scale
                frame_h = frame_h_work / scale
                confidence = max(confidence, min(0.85, p_b))

    # Sample clean outer film rebate tone & grain for optional missing-border padding
    border_px_samples: list[np.ndarray] = []
    for k_side, avail_val in (("top", border_top), ("bottom", border_bot), ("left", border_left), ("right", border_right)):
        if avail_val >= 4.0:
            st_p = side_strips[k_side]
            valid_p = st_p[st_p <= rebate_limit]
            if len(valid_p) >= 20:
                border_px_samples.append(valid_p)
    if border_px_samples:
        all_b = np.concatenate(border_px_samples)
        border_gray = float(np.clip(np.median(all_b), 3.0, 40.0))
        border_noise = float(np.clip(np.std(all_b), 0.6, 4.0))
    else:
        border_gray = 10.0
        border_noise = 1.8

    return {
        "width": w_orig,
        "height": h_orig,
        "cx": cx,
        "cy": cy,
        "frame_w": frame_w,
        "frame_h": frame_h,
        "frame_tilt_deg": frame_tilt_deg,
        "angle_side": chosen_side,
        "side_scores": {k: round(v["score"], 2) for k, v in side_candidates.items()},
        "detected_borders_px": {
            "top": round(border_top, 2),
            "bottom": round(border_bot, 2),
            "left": round(border_left, 2),
            "right": round(border_right, 2),
        },
        "inliers": {"top": n_top, "bottom": n_bot, "left": n_left, "right": n_right},
        "dark_thresh": round(dark_thresh, 2),
        "confidence": round(confidence, 3),
        "has_border": has_border,
        "ai_used": ai_pred is not None,
        "ai_p_border": round(float(ai_pred["p_border"]), 3) if ai_pred is not None else -1.0,
        "is_negative": is_negative,
        "film_base": round(film_base, 2),
        "border_gray": round(border_gray, 2),
        "border_noise": round(border_noise, 2),
        "_raw_gray": raw_gray,
        "_inv_gray": gray,
        "_scale": scale,
    }


def compute_crop_with_even_border(
    det: dict[str, Any],
    border_mode: str = "fixed",
    border_pct: float = 1.5,
    straighten: bool = True,
    orientation: str = "AB",
    film_format: str = "auto",
    pad_border: bool = False,
) -> dict[str, Any]:
    """Compute visual & Lightroom AB-space crop coordinates with equal borders."""
    w = float(det["width"])
    h = float(det["height"])
    if border_mode == "no_crop":
        # Preserve existing crop bounds; only output tilt angle (if film border found) and rotation
        tilt = float(det["frame_tilt_deg"]) if (straighten and det.get("has_border", False)) else 0.0
        lr_l, lr_t, lr_r, lr_b = _visual_to_lr_ab(0.0, 0.0, 1.0, 1.0, orientation)
        aspect = max(w, h) / max(1.0, min(w, h))
        fmt = ("120" if aspect <= 1.22 else "35mm") if film_format == "auto" else film_format
        return {
            "apply_crop_box": False,
            "border_px": 0.0,
            "frame_aspect": round(aspect, 3),
            "detected_format": "120" if aspect <= 1.22 else "35mm",
            "applied_format": fmt,
            "crop_visual": {"CropLeft": 0.0, "CropTop": 0.0, "CropRight": 1.0, "CropBottom": 1.0, "CropAngle": round(tilt, 4)},
            "crop_lr": {"CropLeft": round(lr_l, 6), "CropTop": round(lr_t, 6), "CropRight": round(lr_r, 6), "CropBottom": round(lr_b, 6), "CropAngle": round(tilt, 4)},
        }

    if not det.get("has_border", True):
        # Preserve full borderless photo without cropping internal dark shadows
        lr_l, lr_t, lr_r, lr_b = _visual_to_lr_ab(0.0, 0.0, 1.0, 1.0, orientation)
        aspect = max(w, h) / max(1.0, min(w, h))
        fmt = ("120" if aspect <= 1.22 else "35mm") if film_format == "auto" else film_format
        return {
            "apply_crop_box": True,
            "border_px": 0.0,
            "frame_aspect": round(aspect, 3),
            "detected_format": "120" if aspect <= 1.22 else "35mm",
            "applied_format": fmt,
            "crop_visual": {"CropLeft": 0.0, "CropTop": 0.0, "CropRight": 1.0, "CropBottom": 1.0, "CropAngle": 0.0},
            "crop_lr": {"CropLeft": round(lr_l, 6), "CropTop": round(lr_t, 6), "CropRight": round(lr_r, 6), "CropBottom": round(lr_b, 6), "CropAngle": 0.0},
        }
    cx = float(det["cx"])
    cy = float(det["cy"])
    fw = float(det["frame_w"])
    fh = float(det["frame_h"])
    tilt = float(det["frame_tilt_deg"]) if straighten else 0.0

    # If not straightening, inflate effective axis-aligned frame slightly so tilt corners fit
    if not straighten and abs(det["frame_tilt_deg"]) > 0.05:
        rad = abs(math.radians(det["frame_tilt_deg"]))
        fw_eff = fw * math.cos(rad) + fh * math.sin(rad)
        fh_eff = fh * math.cos(rad) + fw * math.sin(rad)
    else:
        fw_eff, fh_eff = fw, fh

    short_side = min(fw_eff, fh_eff)
    long_side = max(fw_eff, fh_eff)
    frame_aspect = long_side / max(1.0, short_side)
    detected_format = "120" if frame_aspect <= 1.22 else "35mm"
    applied_format = detected_format if film_format == "auto" else film_format

    borders = det["detected_borders_px"]
    min_avail = min(borders["top"], borders["bottom"], borders["left"], borders["right"])

    if border_mode == "crop_out":
        # Inset ~0.25% past the detected frame boundary so zero black rebate remains
        border_px = -max(1.5, min(short_side * 0.05, short_side * 0.0025))
    elif border_mode == "match_min":
        if pad_border:
            pos_b = [float(v) for v in borders.values() if float(v) >= 3.0]
            border_px = float(np.median(pos_b)) if pos_b else short_side * (border_pct / 100.0)
        else:
            border_px = max(0.0, min_avail)
    else:
        border_px = short_side * (border_pct / 100.0)
        if not pad_border:
            if min_avail > 0.0:
                border_px = min(border_px, min_avail)
            elif min_avail == 0.0 and any(v > 0.0 for v in borders.values()):
                border_px = 0.0

    desired_border_px = float(border_px)

    # Clamp border_px so the crop rectangle never exceeds the tilted image bounds
    rad = math.radians(tilt)
    cos_a = abs(math.cos(rad))
    sin_a = abs(math.sin(rad))

    max_dx = min(cx, w - cx)
    max_dy = min(cy, h - cy)

    def _compute_half_sizes(b_px: float) -> tuple[float, float, float]:
        if applied_format == "120":
            half_base = long_side / 2.0
            hw_v = half_base + b_px
            hh_v = half_base + b_px
            max_half_sq = min(max_dx, max_dy) / max(1e-6, cos_a + sin_a)
            if hw_v > max_half_sq:
                hw_v = max_half_sq
                hh_v = max_half_sq
                b_px = max(0.0, max_half_sq - half_base)
            return hw_v, hh_v, b_px
        hw_v = fw_eff / 2.0 + b_px
        hh_v = fh_eff / 2.0 + b_px
        need_x = hw_v * cos_a + hh_v * sin_a
        need_y = hw_v * sin_a + hh_v * cos_a
        if need_x > max_dx or need_y > max_dy:
            overflow_x = max(0.0, (need_x - max_dx) / max(1e-6, cos_a + sin_a))
            overflow_y = max(0.0, (need_y - max_dy) / max(1e-6, cos_a + sin_a))
            shrink = max(overflow_x, overflow_y)
            b_px = max(0.0, b_px - shrink)
            hw_v = fw_eff / 2.0 + b_px
            hh_v = fh_eff / 2.0 + b_px
        return hw_v, hh_v, b_px

    hw, hh, border_px = _compute_half_sizes(border_px)

    # Perimeter guard: verify all 4 crop edges & corners stay strictly inside
    # the clean dark rebate (never clipping into bright outer film holder).
    inv_gray = det.get("_inv_gray")
    g_scale = float(det.get("_scale", 1.0))
    if inv_gray is not None and border_px > 1.0:
        gh, gw = inv_gray.shape
        rebate_ceil = float(det.get("dark_thresh", 25.0)) + 14.0
        cos_t = math.cos(rad)
        sin_t = math.sin(rad)

        def _perimeter_clean(hw_v: float, hh_v: float) -> bool:
            ts = np.linspace(-1.0, 1.0, 32)
            # Sample all 4 sides of the rotated crop box
            pts_local = []
            for t in ts:
                pts_local.append((t * hw_v, -hh_v))
                pts_local.append((t * hw_v, hh_v))
                pts_local.append((-hw_v, t * hh_v))
                pts_local.append((hw_v, t * hh_v))
            bad = 0
            for lx, ly in pts_local:
                ox = (cx + lx * cos_t - ly * sin_t) * g_scale
                oy = (cy + lx * sin_t + ly * cos_t) * g_scale
                ix, iy = int(round(ox)), int(round(oy))
                if ix < 0 or ix >= gw or iy < 0 or iy >= gh:
                    return False
                if float(inv_gray[iy, ix]) > rebate_ceil:
                    bad += 1
                    if bad >= 3:
                        return False
            return True

        while border_px > 0.5 and not _perimeter_clean(hw, hh):
            border_px = max(0.0, border_px - 0.5)
            hw, hh, border_px = _compute_half_sizes(border_px)

    # Wait: in Lightroom, CropLeft/Top/Right/Bottom when CropAngle != 0 are defined
    # in the rotated frame centered at image center (w/2, h/2), NOT at (cx, cy)!
    # Project (cx, cy) offset into the frame rotated by `tilt` around (w/2, h/2):
    dx_c = cx - w / 2.0
    dy_c = cy - h / 2.0
    # Frame axes u_vec = (cos(tilt), sin(tilt)), v_vec = (-sin(tilt), cos(tilt))
    c_rot_x = w / 2.0 + dx_c * math.cos(rad) + dy_c * math.sin(rad)
    c_rot_y = h / 2.0 - dx_c * math.sin(rad) + dy_c * math.cos(rad)

    pad_unrot_px = {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0}

    if pad_border and border_mode in ("fixed", "match_min") and desired_border_px > 0.5:
        target_b = desired_border_px
        base_hw = (long_side / 2.0) if applied_format == "120" else (fw_eff / 2.0)
        base_hh = (long_side / 2.0) if applied_format == "120" else (fh_eff / 2.0)

        # Keep whatever genuine clean border exists on each side up to target_b,
        # clamping independently against tilted image bounds and outer film holder.
        kept = {
            "left": min(target_b, max(0.0, float(borders["left"]))),
            "right": min(target_b, max(0.0, float(borders["right"]))),
            "top": min(target_b, max(0.0, float(borders["top"]))),
            "bottom": min(target_b, max(0.0, float(borders["bottom"]))),
        }

        cos_t = math.cos(rad)
        sin_t = math.sin(rad)
        gh, gw = inv_gray.shape if inv_gray is not None else (0, 0)
        rebate_ceil = float(det.get("dark_thresh", 25.0)) + 14.0

        def _side_fits(s_name: str, val: float) -> bool:
            if s_name == "left":
                lx_const, u0, u1, is_x = -(base_hw + val), -base_hh, base_hh, True
                if c_rot_x + lx_const < 0.0:
                    return False
            elif s_name == "right":
                lx_const, u0, u1, is_x = (base_hw + val), -base_hh, base_hh, True
                if c_rot_x + lx_const > w:
                    return False
            elif s_name == "top":
                ly_const, u0, u1, is_x = -(base_hh + val), -base_hw, base_hw, False
                if c_rot_y + ly_const < 0.0:
                    return False
            else:
                ly_const, u0, u1, is_x = (base_hh + val), -base_hw, base_hw, False
                if c_rot_y + ly_const > h:
                    return False

            ts = np.linspace(u0, u1, 24)
            bad = 0
            for t in ts:
                lx = lx_const if is_x else float(t)
                ly = float(t) if is_x else ly_const
                ox = cx + lx * cos_t - ly * sin_t
                oy = cy + lx * sin_t + ly * cos_t
                if ox < 0.0 or ox >= w or oy < 0.0 or oy >= h:
                    return False
                if inv_gray is not None and val > 1.0:
                    ix, iy = int(round(ox * g_scale)), int(round(oy * g_scale))
                    if ix < 0 or ix >= gw or iy < 0 or iy >= gh:
                        return False
                    if float(inv_gray[iy, ix]) > rebate_ceil:
                        bad += 1
                        if bad >= 3:
                            return False
            return True

        for s_name in ("left", "right", "top", "bottom"):
            while kept[s_name] > 0.5 and not _side_fits(s_name, kept[s_name]):
                kept[s_name] = max(0.0, kept[s_name] - 1.0)

        vis_left = float(np.clip((c_rot_x - (base_hw + kept["left"])) / w, 0.0, 1.0))
        vis_right = float(np.clip((c_rot_x + (base_hw + kept["right"])) / w, 0.0, 1.0))
        vis_top = float(np.clip((c_rot_y - (base_hh + kept["top"])) / h, 0.0, 1.0))
        vis_bottom = float(np.clip((c_rot_y + (base_hh + kept["bottom"])) / h, 0.0, 1.0))

        # Recompute actual kept pixels after any [0..1] clamp so target + pad stays exact
        kept_l_act = max(0.0, (c_rot_x - vis_left * w) - base_hw)
        kept_r_act = max(0.0, (vis_right * w - c_rot_x) - base_hw)
        kept_t_act = max(0.0, (c_rot_y - vis_top * h) - base_hh)
        kept_b_act = max(0.0, (vis_bottom * h - c_rot_y) - base_hh)

        pad_unrot_px = {
            "left": round(max(0.0, target_b - kept_l_act), 2),
            "right": round(max(0.0, target_b - kept_r_act), 2),
            "top": round(max(0.0, target_b - kept_t_act), 2),
            "bottom": round(max(0.0, target_b - kept_b_act), 2),
        }
        border_px = target_b
    else:
        vis_left = float(np.clip((c_rot_x - hw) / w, 0.0, 1.0))
        vis_right = float(np.clip((c_rot_x + hw) / w, 0.0, 1.0))
        vis_top = float(np.clip((c_rot_y - hh) / h, 0.0, 1.0))
        vis_bottom = float(np.clip((c_rot_y + hh) / h, 0.0, 1.0))

        if applied_format == "120":
            # Guarantee exact 1:1 pixel aspect ratio even if clipping touched an edge
            box_w = (vis_right - vis_left) * w
            box_h = (vis_bottom - vis_top) * h
            sq = min(box_w, box_h)
            mid_x = 0.5 * (vis_left + vis_right) * w
            mid_y = 0.5 * (vis_top + vis_bottom) * h
            vis_left = float(np.clip((mid_x - sq / 2.0) / w, 0.0, 1.0))
            vis_right = float(np.clip((mid_x + sq / 2.0) / w, 0.0, 1.0))
            vis_top = float(np.clip((mid_y - sq / 2.0) / h, 0.0, 1.0))
            vis_bottom = float(np.clip((mid_y + sq / 2.0) / h, 0.0, 1.0))

    # Lightroom CropAngle rotates the crop rectangle:
    # positive (+) = clockwise crop rectangle rotation (levels a clockwise-tilted frame).
    vis_crop_angle = tilt
    ori_upper = (orientation or "AB").upper().strip()
    lr_crop_angle = -vis_crop_angle if ori_upper in ("BA", "DC", "CB", "AD") else vis_crop_angle

    lr_left, lr_top, lr_right, lr_bottom = _visual_to_lr_ab(
        vis_left, vis_top, vis_right, vis_bottom, orientation
    )

    return {
        "apply_crop_box": True,
        "pad_unrot_px": pad_unrot_px,
        "border_px": round(border_px, 2),
        "frame_aspect": round(frame_aspect, 3),
        "detected_format": detected_format,
        "applied_format": applied_format,
        "crop_visual": {
            "CropLeft": round(vis_left, 6),
            "CropTop": round(vis_top, 6),
            "CropRight": round(vis_right, 6),
            "CropBottom": round(vis_bottom, 6),
            "CropAngle": round(vis_crop_angle, 4),
        },
        "crop_lr": {
            "CropLeft": round(lr_left, 6),
            "CropTop": round(lr_top, 6),
            "CropRight": round(lr_right, 6),
            "CropBottom": round(lr_bottom, 6),
            "CropAngle": round(lr_crop_angle, 4),
        },
    }


def _visual_to_lr_ab(
    left: float, top: float, right: float, bottom: float, orientation: str
) -> tuple[float, float, float, float]:
    """Map normalized visual crop box to Lightroom's internal AB sensor space."""
    ori = (orientation or "AB").upper().strip()
    if ori == "AB":
        return left, top, right, bottom
    if ori == "BC":
        # 90 deg CW display: raw (x, y) -> visual (1 - y, x) => raw = (y_vis, 1 - x_vis)
        return top, 1.0 - right, bottom, 1.0 - left
    if ori == "CD":
        # 180 deg display
        return 1.0 - right, 1.0 - bottom, 1.0 - left, 1.0 - top
    if ori == "DA":
        # 270 deg CW (90 deg CCW) display: raw (x, y) -> visual (y, 1 - x) => raw = (1 - y_vis, x_vis)
        return 1.0 - bottom, left, 1.0 - top, right
    if ori == "BA":
        # Horizontal mirror
        return 1.0 - right, top, 1.0 - left, bottom
    if ori == "DC":
        # Vertical mirror
        return left, 1.0 - bottom, right, 1.0 - top
    if ori == "CB":
        return 1.0 - bottom, 1.0 - right, 1.0 - top, 1.0 - left
    if ori == "AD":
        return top, left, bottom, right
    return left, top, right, bottom


MODEL_FILENAME = "orientation_model_v2_0.9882.onnx"
BORDER_MODEL_FILENAME = "film_border_v1.onnx"
_ORT_SESSIONS: dict[str, Any] = {}


def _find_model_file(filename: str, explicit_model_path: str | None = None) -> Path | None:
    """Locate an ONNX model file across explicit, dev, PyInstaller, and AppData paths."""
    candidates: list[Path] = []
    if explicit_model_path:
        candidates.append(Path(explicit_model_path))

    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / "models" / filename,
        exe_dir.parent / "models" / filename,
        exe_dir.parent.parent / "models" / filename,
        Path(__file__).resolve().parent / "models" / filename,
    ])

    import os
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "FilmBorderCrop" / "models" / filename)
    candidates.append(
        Path.home() / "Library" / "Application Support" / "FilmBorderCrop" / "models" / filename
    )

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _get_ort_session(filename: str, explicit_model_path: str | None = None):
    """Lazily load and cache an ONNX Runtime CPU session for the named model."""
    cache_key = explicit_model_path or filename
    if cache_key in _ORT_SESSIONS:
        return _ORT_SESSIONS[cache_key]
    model_path = _find_model_file(filename, explicit_model_path)
    if model_path is None:
        return None
    try:
        import onnxruntime as ort
        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        _ORT_SESSIONS[cache_key] = sess
        return sess
    except Exception:
        return None


def _find_orientation_model(explicit_model_path: str | None = None) -> Path | None:
    """Locate the ONNX orientation model across dev, PyInstaller, and AppData paths."""
    return _find_model_file(MODEL_FILENAME, explicit_model_path)


def _get_orientation_session(explicit_model_path: str | None = None):
    """Lazily load ONNX orientation classifier if available."""
    return _get_ort_session(MODEL_FILENAME, explicit_model_path)


def _sigmoid_np(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


def _predict_border_ai(img: Image.Image, explicit_model_path: str | None = None) -> dict[str, Any] | None:
    """Run lightweight CoordUNetBorderNet ONNX semantic mask + global attribute inference."""
    sess = _get_ort_session(BORDER_MODEL_FILENAME, explicit_model_path)
    if sess is None:
        return None
    try:
        small = img.convert("RGB").resize((256, 256), Image.Resampling.BILINEAR)
        arr = (np.asarray(small, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
        mask_logits, attrs = sess.run(None, {"image": arr})
        mask = _sigmoid_np(mask_logits[0, 0]).astype(np.float32)
        a = attrs[0]

        c0, c1 = int(256 * 0.2), int(256 * 0.8)
        prof_y = np.median(mask[:, c0:c1], axis=1)
        prof_x = np.median(mask[c0:c1, :], axis=0)
        idx_y = np.where(prof_y >= 0.5)[0]
        idx_x = np.where(prof_x >= 0.5)[0]
        if len(idx_x) >= 16 and len(idx_y) >= 16:
            m_left = float(idx_x[0]) / 256.0
            m_right = 1.0 - float(idx_x[-1] + 1) / 256.0
            m_top = float(idx_y[0]) / 256.0
            m_bottom = 1.0 - float(idx_y[-1] + 1) / 256.0
        else:
            m_left = m_right = m_top = m_bottom = 0.0

        return {
            "mask": mask,
            "margins": {
                "left": max(0.0, m_left),
                "right": max(0.0, m_right),
                "top": max(0.0, m_top),
                "bottom": max(0.0, m_bottom),
            },
            "tilt_deg": float(np.tanh(a[4]) * 8.0),
            "p_border": float(_sigmoid_np(a[5])),
            "p_neg": float(_sigmoid_np(a[6])),
            "p_120": float(_sigmoid_np(a[7])),
        }
    except Exception:
        return None


def _render_cropped_positive(
    img: Image.Image,
    crop_info: dict[str, Any],
    tone_curve: list[int] | None = None,
) -> Image.Image:
    """Apply optional B&W inversion curve, straighten angle, and crop to visual box."""
    w, h = img.size
    cv = crop_info["crop_visual"]
    out_img = img
    if tone_curve and len(tone_curve) >= 4:
        xs = np.array(tone_curve[0::2], dtype=np.float64)
        ys = np.array(tone_curve[1::2], dtype=np.float64)
        lut = np.interp(np.arange(256, dtype=np.float64), xs, ys)
        lut_u8 = np.clip(np.round(lut), 0, 255).astype(np.uint8)
        g_arr = np.asarray(img.convert("L"))
        out_img = Image.fromarray(lut_u8[g_arr], mode="L").convert("RGB")

    # CropAngle > 0 rotates the crop rectangle CW, which rotates the resulting image CCW.
    # PIL.Image.rotate(angle) rotates CCW for positive angles, so pass +CropAngle.
    rotated = out_img.rotate(cv["CropAngle"], resample=Image.Resampling.BICUBIC, expand=False)
    box = (
        int(round(cv["CropLeft"] * w)),
        int(round(cv["CropTop"] * h)),
        int(round(cv["CropRight"] * w)),
        int(round(cv["CropBottom"] * h)),
    )
    return rotated.crop(box)


def _detect_upright_rotation(
    pos_img: Image.Image,
    min_conf: float = 0.72,
    model_path: str | None = None,
) -> tuple[int, float]:
    """Predict clockwise rotation (0, 90, 180, 270) needed to make photo upright.

    Returns (rotate_cw_deg, confidence). Only returns non-zero rotation when
    prediction confidence >= min_conf.
    """
    sess = _get_orientation_session(model_path)
    if sess is None:
        return 0, 0.0

    # Trim outer 4% border so film rebate doesn't distract the orientation model
    pw, ph = pos_img.size
    mx, my = max(2, int(pw * 0.04)), max(2, int(ph * 0.04))
    inner_im = pos_img.crop((mx, my, max(mx + 16, pw - mx), max(my + 16, ph - my)))

    im_r = inner_im.convert("RGB").resize((416, 416), Image.Resampling.BICUBIC)
    left = (416 - 384) // 2
    im_c = im_r.crop((left, left, left + 384, left + 384))
    arr = np.asarray(im_c, dtype=np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    arr = (arr - mean) / std
    arr = np.transpose(arr, (2, 0, 1))[None, ...]

    in_name = sess.get_inputs()[0].name
    logits = sess.run(None, {in_name: arr})[0][0]
    exps = np.exp(logits - np.max(logits))
    probs = exps / np.sum(exps)

    cls = int(np.argmax(probs))
    conf = float(probs[cls])
    # Verified class mapping: 0 -> 0°, 1 -> 90° CW, 2 -> 180°, 3 -> 270° CW
    cls_to_cw = {0: 0, 1: 90, 2: 180, 3: 270}
    rot_cw = cls_to_cw.get(cls, 0) if conf >= min_conf else 0
    return rot_cw, round(conf, 3)


def _save_debug_images(
    img: Image.Image,
    det: dict[str, Any],
    crop_info: dict[str, Any],
    debug_out: str | None,
    render_out: str | None,
    tone_curve: list[int] | None = None,
    rotate_cw: int = 0,
    flip_horizontal: bool = False,
) -> None:
    """Save visual inspection overlay and/or straightened-cropped output."""
    w, h = img.size
    tilt = float(det["frame_tilt_deg"])
    rad = math.radians(tilt)

    if debug_out:
        overlay = img.convert("RGB")
        draw = ImageDraw.Draw(overlay)

        # Draw inner detected frame (green)
        cx, cy = det["cx"], det["cy"]
        hw_in, hh_in = det["frame_w"] / 2.0, det["frame_h"] / 2.0
        cos_t, sin_t = math.cos(rad), math.sin(rad)

        def rot_pt(lx: float, ly: float) -> tuple[float, float]:
            return (cx + lx * cos_t - ly * sin_t, cy + lx * sin_t + ly * cos_t)

        in_poly = [
            rot_pt(-hw_in, -hh_in),
            rot_pt(hw_in, -hh_in),
            rot_pt(hw_in, hh_in),
            rot_pt(-hw_in, hh_in),
        ]
        draw.polygon(in_poly, outline=(0, 255, 100), width=2)

        # Draw target crop box (red)
        cv = crop_info["crop_visual"]
        ang = math.radians(cv["CropAngle"])
        ca, sa = math.cos(ang), math.sin(ang)
        x0, x1 = cv["CropLeft"] * w, cv["CropRight"] * w
        y0, y1 = cv["CropTop"] * h, cv["CropBottom"] * h

        def unrot_center(rx: float, ry: float) -> tuple[float, float]:
            dx, dy = rx - w / 2.0, ry - h / 2.0
            return (w / 2.0 + dx * ca - dy * sa, h / 2.0 + dx * sa + dy * ca)

        crop_poly = [
            unrot_center(x0, y0),
            unrot_center(x1, y0),
            unrot_center(x1, y1),
            unrot_center(x0, y1),
        ]
        draw.polygon(crop_poly, outline=(255, 60, 60), width=2)
        overlay.save(debug_out, quality=95)

    if render_out:
        out_cropped = _render_cropped_positive(img, crop_info, tone_curve=tone_curve)
        if rotate_cw:
            out_cropped = out_cropped.rotate(-rotate_cw, expand=True)
        if flip_horizontal:
            out_cropped = out_cropped.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        out_cropped.save(render_out, quality=95)


def _compute_rotated_pad_fracs(
    det: dict[str, Any],
    crop_info: dict[str, Any],
    rotate_cw: int,
    flip_horizontal: bool = False,
) -> dict[str, float]:
    """Convert unrotated padding pixel counts into normalized upright export fractions."""
    pu = crop_info.get("pad_unrot_px") or {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0}
    pl, pt, pr, pb = float(pu["left"]), float(pu["top"]), float(pu["right"]), float(pu["bottom"])
    if max(pl, pt, pr, pb) <= 0.5:
        return {
            "pad_left_frac": 0.0,
            "pad_top_frac": 0.0,
            "pad_right_frac": 0.0,
            "pad_bottom_frac": 0.0,
        }

    w = float(det["width"])
    h = float(det["height"])
    cv = crop_info["crop_visual"]
    box_w = max(1.0, (float(cv["CropRight"]) - float(cv["CropLeft"])) * w)
    box_h = max(1.0, (float(cv["CropBottom"]) - float(cv["CropTop"])) * h)

    deg = ((int(rotate_cw) % 360) + 360) % 360
    if deg == 90:
        rl, rt, rr, rb = pb, pl, pt, pr
        rw, rh = box_h, box_w
    elif deg == 180:
        rl, rt, rr, rb = pr, pb, pl, pt
        rw, rh = box_w, box_h
    elif deg == 270:
        rl, rt, rr, rb = pt, pr, pb, pl
        rw, rh = box_h, box_w
    else:
        rl, rt, rr, rb = pl, pt, pr, pb
        rw, rh = box_w, box_h

    if flip_horizontal:
        rl, rr = rr, rl

    return {
        "pad_left_frac": round(rl / rw, 6),
        "pad_top_frac": round(rt / rh, 6),
        "pad_right_frac": round(rr / rw, 6),
        "pad_bottom_frac": round(rb / rh, 6),
    }


def _apply_film_border_padding(
    img_path: Path,
    left_frac: float,
    top_frac: float,
    right_frac: float,
    bottom_frac: float,
    pad_gray: float = 10.0,
    pad_noise: float = 1.8,
    force_square: bool = False,
    flip_horizontal: bool = False,
) -> tuple[int, int]:
    """Optionally flip horizontally and paint synthetic dark film border around an image in-place."""
    with Image.open(img_path) as im:
        exif_bytes = im.info.get("exif")
        icc_profile = im.info.get("icc_profile")
        orig_mode = im.mode
        w0, h0 = im.size

        pl = max(0, int(round(w0 * max(0.0, left_frac))))
        pr = max(0, int(round(w0 * max(0.0, right_frac))))
        pt = max(0, int(round(h0 * max(0.0, top_frac))))
        pb = max(0, int(round(h0 * max(0.0, bottom_frac))))

        if max(pl, pt, pr, pb) == 0 and (not force_square or w0 == h0):
            if not flip_horizontal:
                return w0, h0
            out_im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            out_w, out_h = out_im.size
        else:
            work = im.convert("RGB") if orig_mode != "RGB" else im.copy()
            if flip_horizontal:
                work = work.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            w, h = work.size
            out_w = w + pl + pr
            out_h = h + pt + pb
            if force_square and out_w != out_h:
                diff = abs(out_w - out_h)
                if out_w < out_h:
                    add_l = diff // 2
                    pl += add_l
                    pr += diff - add_l
                    out_w = w + pl + pr
                else:
                    add_t = diff // 2
                    pt += add_t
                    pb += diff - add_t
                    out_h = h + pt + pb

            rng = np.random.default_rng(42)
            base_noise = rng.normal(float(pad_gray), float(max(0.2, pad_noise)), size=(out_h, out_w))
            base_u8 = np.clip(np.rint(base_noise), 0, 255).astype(np.uint8)
            canvas = np.repeat(base_u8[:, :, None], 3, axis=2)
            src_arr = np.asarray(work, dtype=np.uint8)
            canvas[pt : pt + h, pl : pl + w, :] = src_arr
            out_im = Image.fromarray(canvas, mode="RGB")
            if orig_mode == "L":
                out_im = out_im.convert("L")

    save_kwargs: dict[str, Any] = {}
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    ext = img_path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        save_kwargs["quality"] = 98
        save_kwargs["subsampling"] = 0
    elif ext in (".tif", ".tiff"):
        save_kwargs["compression"] = "tiff_adobe_deflate"

    out_im.save(img_path, **save_kwargs)
    return out_w, out_h


def _write_kv_file(path: str, data: dict[str, Any]) -> None:
    """Write flat key=value output for simple, dependency-free Lua parsing."""
    lines: list[str] = []
    if data.get("ok"):
        lr = data["crop_lr"]
        lines.append("ok=1")
        lines.append(f"apply_crop_box={1 if data.get('apply_crop_box', True) else 0}")
        lines.append(f"CropLeft={lr['CropLeft']}")
        lines.append(f"CropTop={lr['CropTop']}")
        lines.append(f"CropRight={lr['CropRight']}")
        lines.append(f"CropBottom={lr['CropBottom']}")
        lines.append(f"CropAngle={lr['CropAngle']}")
        lines.append(f"border_px={data['border_px']}")
        lines.append(f"frame_tilt_deg={round(float(data['frame_tilt_deg']), 3)}")
        lines.append(f"angle_side={data.get('angle_side', 'best')}")
        lines.append(f"applied_format={data.get('applied_format', '35mm')}")
        lines.append(f"is_negative={1 if data.get('is_negative') else 0}")
        lines.append(f"rotate_cw={int(data.get('rotate_cw', 0))}")
        lines.append(f"rotate_conf={data.get('rotate_conf', 0.0)}")
        lines.append(f"flip_horizontal={1 if data.get('flip_horizontal') else 0}")
        lines.append(f"pad_left_frac={data.get('pad_left_frac', 0.0)}")
        lines.append(f"pad_top_frac={data.get('pad_top_frac', 0.0)}")
        lines.append(f"pad_right_frac={data.get('pad_right_frac', 0.0)}")
        lines.append(f"pad_bottom_frac={data.get('pad_bottom_frac', 0.0)}")
        lines.append(f"pad_gray={data.get('border_gray', 10.0)}")
        lines.append(f"pad_noise={data.get('border_noise', 1.8)}")
        if data.get("tone_curve"):
            lines.append("ToneCurvePV2012=" + ",".join(str(v) for v in data["tone_curve"]))
        lines.append(f"confidence={data['confidence']}")
        lines.append(f"ai_used={1 if data.get('ai_used') else 0}")
        lines.append(f"ai_p_border={data.get('ai_p_border', -1.0)}")
    else:
        err = str(data.get("error", "Unknown error")).replace("\r", " ").replace("\n", " ")
        lines.append("ok=0")
        lines.append(f"error={err}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Detect film border and compute even crop.")
    parser.add_argument("image_path", help="Path to preview JPEG/image file")
    parser.add_argument("--border-mode", choices=["fixed", "match_min", "crop_out", "no_crop"], default="fixed")
    parser.add_argument("--border-pct", type=float, default=1.5, help="Border width in %% of short side")
    parser.add_argument("--straighten", type=int, default=1, help="1 to auto-straighten tilt, 0 to skip")
    parser.add_argument("--max-angle", type=float, default=6.0, help="Max tilt angle in degrees")
    parser.add_argument("--threshold-offset", type=float, default=0.0, help="Dark threshold adjustment")
    parser.add_argument(
        "--angle-source",
        choices=["best", "top", "bottom", "left", "right"],
        default="best",
        help="Which side to use for tilt angle ('best' picks single clearest side)",
    )
    parser.add_argument(
        "--film-format",
        choices=["auto", "35mm", "120"],
        default="auto",
        help="Negative format ('auto' detects 35mm vs 120 1:1)",
    )
    parser.add_argument(
        "--bw-mode",
        choices=["auto", "crop_only", "force_invert"],
        default="auto",
        help="B&W inversion mode",
    )
    parser.add_argument(
        "--bw-contrast",
        choices=["soft", "natural", "punchy"],
        default="natural",
        help="Contrast preset for B&W inversion",
    )
    parser.add_argument("--bw-brightness", type=float, default=0.0, help="Positive midtone offset (-30..30)")
    parser.add_argument("--auto-rotate", type=int, default=1, help="1 to auto-detect 0/90/180/270 upright rotation")
    parser.add_argument("--auto-rotate-min-conf", type=float, default=0.72, help="Min confidence to apply 90/180/270 rotation")
    parser.add_argument("--flip-horizontal", type=int, default=0, help="1 if film was scanned emulsion-side down (mirrored horizontally)")
    parser.add_argument("--flip-apply", type=int, default=0, help="1 to mirror image_path horizontally in-place")
    parser.add_argument("--is-inverted", type=int, default=-1, help="Hint from LrC: 1=already positive, 0=raw negative, -1=auto")
    parser.add_argument("--orientation", default="AB", help="Lightroom Develop orientation code")
    parser.add_argument("--model-path", default=None, help="Optional explicit path to orientation ONNX model")
    parser.add_argument("--border-model-path", default=None, help="Optional explicit path to border detection ONNX model")
    parser.add_argument("--pad-border", type=int, default=0, help="1 to compute border padding fractions for missing sides")
    parser.add_argument("--pad-apply", type=int, default=0, help="1 to paint padding onto image_path in-place")
    parser.add_argument("--pad-left", type=float, default=0.0, help="Left pad fraction (for --pad-apply 1)")
    parser.add_argument("--pad-top", type=float, default=0.0, help="Top pad fraction (for --pad-apply 1)")
    parser.add_argument("--pad-right", type=float, default=0.0, help="Right pad fraction (for --pad-apply 1)")
    parser.add_argument("--pad-bottom", type=float, default=0.0, help="Bottom pad fraction (for --pad-apply 1)")
    parser.add_argument("--pad-gray", type=float, default=10.0, help="Film border gray brightness (0..255)")
    parser.add_argument("--pad-noise", type=float, default=1.8, help="Film border grain std")
    parser.add_argument("--pad-square", type=int, default=0, help="1 to enforce exact 1:1 output after padding")
    parser.add_argument("--out-kv", default=None, help="Optional path to write key=value output")
    parser.add_argument("--debug-out", default=None, help="Optional path for debug overlay JPEG")
    parser.add_argument("--render-out", default=None, help="Optional path for cropped preview JPEG")
    args = parser.parse_args()

    img_path = Path(args.image_path)
    if args.pad_apply or args.flip_apply:
        if not img_path.is_file():
            return 1
        try:
            ow, oh = _apply_film_border_padding(
                img_path,
                left_frac=args.pad_left if args.pad_apply else 0.0,
                top_frac=args.pad_top if args.pad_apply else 0.0,
                right_frac=args.pad_right if args.pad_apply else 0.0,
                bottom_frac=args.pad_bottom if args.pad_apply else 0.0,
                pad_gray=args.pad_gray,
                pad_noise=args.pad_noise,
                force_square=bool(args.pad_square) if args.pad_apply else False,
                flip_horizontal=bool(args.flip_apply),
            )
            print(json.dumps({"ok": True, "padded_w": ow, "padded_h": oh, "flipped": bool(args.flip_apply)}))
            return 0
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1

    if not img_path.is_file():
        err_res = {"ok": False, "error": f"File not found: {img_path}"}
        if args.out_kv:
            _write_kv_file(args.out_kv, err_res)
        print(json.dumps(err_res))
        return 1

    try:
        with Image.open(img_path) as img:
            raw_probe = np.asarray(img.convert("L"), dtype=np.float32)
            if args.bw_mode == "crop_only":
                is_neg = False
            elif args.bw_mode == "force_invert":
                is_neg = True
            elif args.is_inverted == 1:
                is_neg = False
            elif args.is_inverted == 0:
                is_neg = _is_likely_negative(raw_probe)
            else:
                is_neg = _is_likely_negative(raw_probe)

            det = detect_film_frame(
                img,
                max_angle_deg=args.max_angle,
                threshold_offset=args.threshold_offset,
                angle_source=args.angle_source,
                is_negative=is_neg,
                film_format=args.film_format,
                border_model_path=args.border_model_path,
            )
            raw_gray = det.pop("_raw_gray", None)
            tone_curve = None
            if is_neg and raw_gray is not None:
                tone_curve = _build_bw_tone_curve(
                    raw_gray,
                    det,
                    film_base=float(det["film_base"]),
                    contrast_mode=args.bw_contrast,
                    brightness_offset=args.bw_brightness,
                )

            crop_info = compute_crop_with_even_border(
                det,
                border_mode=args.border_mode,
                border_pct=args.border_pct,
                straighten=bool(args.straighten),
                orientation=args.orientation,
                film_format=args.film_format,
                pad_border=bool(args.pad_border),
            )
            det.pop("_inv_gray", None)
            det.pop("_scale", None)

            flip_h = bool(args.flip_horizontal)
            rotate_cw, rotate_conf = 0, 0.0
            if args.auto_rotate:
                pos_preview = _render_cropped_positive(img, crop_info, tone_curve=tone_curve)
                if flip_h:
                    # Feed an un-mirrored image to the upright AI, then convert
                    # post-flip rotation to pre-flip Lightroom rotation: (360 - deg) % 360.
                    pos_preview = pos_preview.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                rot_upright, rotate_conf = _detect_upright_rotation(
                    pos_preview,
                    min_conf=args.auto_rotate_min_conf,
                    model_path=args.model_path,
                )
                rotate_cw = ((360 - rot_upright) % 360) if (flip_h and rot_upright) else rot_upright

            pad_fracs = (
                _compute_rotated_pad_fracs(det, crop_info, rotate_cw, flip_horizontal=flip_h)
                if args.pad_border
                else {}
            )

            if args.debug_out or args.render_out:
                _save_debug_images(
                    img,
                    det,
                    crop_info,
                    args.debug_out,
                    args.render_out,
                    tone_curve=tone_curve,
                    rotate_cw=rotate_cw,
                    flip_horizontal=flip_h,
                )
    except Exception as exc:
        err_res = {"ok": False, "error": str(exc)}
        if args.out_kv:
            _write_kv_file(args.out_kv, err_res)
        print(json.dumps(err_res))
        return 1

    result = {
        "ok": True,
        **det,
        **crop_info,
        **pad_fracs,
        "rotate_cw": rotate_cw,
        "rotate_conf": rotate_conf,
        "flip_horizontal": flip_h,
    }
    if tone_curve:
        result["tone_curve"] = tone_curve
    if args.out_kv:
        _write_kv_file(args.out_kv, result)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
