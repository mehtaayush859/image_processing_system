import { describeStep, MAX_SIDE, parseSide, pngFromBase64, toSpec, type Step } from "./transform";

const steps: Step[] = [
  { op: "rotate", degrees_cw: 90 },
  { op: "flip", axis: "vertical" },
  { op: "grayscale" },
  { op: "resize", width: 640, height: 480 },
];

it("builds the spec the API takes, with or without a thumbnail", () => {
  expect(toSpec(steps, null)).toEqual({ ops: steps });
  expect(toSpec([], { max_width: 128, max_height: 64 })).toEqual({
    ops: [],
    thumbnail: { max_width: 128, max_height: 64 },
  });
});

it("copies the steps, so later edits cannot change a sent spec", () => {
  const mine = [...steps];
  const spec = toSpec(mine, null);
  mine.pop();
  expect(spec.ops).toHaveLength(4);
});

it("describes every step in words", () => {
  expect(steps.map(describeStep)).toEqual([
    "Rotate 90° clockwise",
    "Flip vertically",
    "Grayscale",
    "Resize to 640 × 480",
  ]);
  expect(describeStep({ op: "flip", axis: "horizontal" })).toBe("Flip horizontally");
});

it.each([
  ["1", 1],
  [" 640 ", 640],
  [String(MAX_SIDE), MAX_SIDE],
  ["0", null],
  [String(MAX_SIDE + 1), null],
  ["12.5", null],
  ["-3", null],
  ["1e3", null],
  ["", null],
  ["999999", null],
])("parses the side %j as %j", (text, expected) => {
  expect(parseSide(text)).toBe(expected);
});

it("decodes base64 PNG bytes into a PNG blob", async () => {
  const blob = pngFromBase64(btoa(String.fromCharCode(137, 80, 78, 71)));
  expect(blob.type).toBe("image/png");
  expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([137, 80, 78, 71]);
});
