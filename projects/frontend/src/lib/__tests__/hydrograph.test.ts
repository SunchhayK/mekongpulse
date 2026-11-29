import { describe, expect, test } from "bun:test";
import {
  computeChartMetrics,
  drawRoundRect,
  resolvePointerSampleIndex,
  type RoundRectContext,
} from "../hydrograph-utils";

describe("resolvePointerSampleIndex", () => {
  const samples = [
    { time: 0 },
    { time: 1000 },
    { time: 2000 },
    { time: 3000 },
    { time: 4000 },
  ];

  test("maps touch/pointer X coordinates on a 360px mobile viewport and clamps x < 0 and x > width", () => {
    const metrics = computeChartMetrics(360);
    const plotLeft = metrics.padding.left;
    const plotWidth = metrics.width - metrics.padding.left - metrics.padding.right;
    const rectLeft = 16;
    const rectWidth = metrics.width;

    // x < 0 clamps to index 0
    expect(
      resolvePointerSampleIndex(samples, rectLeft - 30, rectLeft, rectWidth, plotLeft, plotWidth, 0, 4000),
    ).toBe(0);

    // x > width clamps to last index
    expect(
      resolvePointerSampleIndex(
        samples,
        rectLeft + rectWidth + 50,
        rectLeft,
        rectWidth,
        plotLeft,
        plotWidth,
        0,
        4000,
      ),
    ).toBe(4);

    // Midpoint of the plot maps to the middle sample (index 2)
    const midClientX = rectLeft + plotLeft + plotWidth / 2;
    expect(
      resolvePointerSampleIndex(samples, midClientX, rectLeft, rectWidth, plotLeft, plotWidth, 0, 4000),
    ).toBe(2);
  });

  test("handles empty and single-sample arrays safely", () => {
    expect(resolvePointerSampleIndex([], 50, 0, 360, 40, 280, 0, 1000)).toBe(-1);
    expect(resolvePointerSampleIndex([{ time: 500 }], 50, 0, 360, 40, 280, 500, 500)).toBe(0);
  });
});

describe("computeChartMetrics", () => {
  test("sizes canvas to container width on 360px mobile so text remains readable", () => {
    const mobile = computeChartMetrics(360);
    expect(mobile.width).toBe(360);
    expect(mobile.isCompact).toBe(true);
    expect(mobile.fontSize).toBeGreaterThanOrEqual(11);
    expect(mobile.height).toBeGreaterThanOrEqual(220);
  });
});

describe("drawRoundRect", () => {
  test("falls back cleanly when ctx.roundRect is undefined (older Android/iOS webviews)", () => {
    const ops: string[] = [];
    const ctx: RoundRectContext = {
      roundRect: undefined,
      beginPath: () => ops.push("beginPath"),
      moveTo: () => ops.push("moveTo"),
      lineTo: () => ops.push("lineTo"),
      quadraticCurveTo: () => ops.push("quadraticCurveTo"),
      closePath: () => ops.push("closePath"),
    };

    drawRoundRect(ctx, 10, 20, 80, 18, 9);

    expect(ops[0]).toBe("beginPath");
    expect(ops[1]).toBe("moveTo");
    expect(ops.filter((op) => op === "quadraticCurveTo")).toHaveLength(4);
    expect(ops[ops.length - 1]).toBe("closePath");
  });

  test("uses native ctx.roundRect when available", () => {
    let calledWith: number[] | null = null;
    const ctx: RoundRectContext = {
      roundRect: (x, y, w, h, r) => {
        calledWith = [x, y, w, h, typeof r === "number" ? r : r?.[0] ?? 0];
      },
      beginPath: () => {},
      moveTo: () => {},
      lineTo: () => {},
      quadraticCurveTo: () => {},
      closePath: () => {},
    };

    drawRoundRect(ctx, 10, 20, 80, 18, 12);
    // Radius clamped to height / 2 = 9
    expect(calledWith).toEqual([10, 20, 80, 18, 9]);
  });
});
