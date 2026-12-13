import { isUlid } from "./ids";

it.each([
  ["01JF0000000000000000000001", true],
  ["01jf0000000000000000000001", false], // lowercase is not what the server issues
  ["01JF000000000000000000000I", false], // I, L, O, U are not in Crockford base32
  ["01JF00000000000000000000001", false],
  ["../keys", false],
  ["", false],
  [null, false],
])("isUlid(%j) is %j", (value, expected) => {
  expect(isUlid(value)).toBe(expected);
});
