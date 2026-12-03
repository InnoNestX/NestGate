// Typings for the two Node built-ins the tests use. @types/node cannot be loaded next to
// @cloudflare/workers-types (both declare Request, Response, crypto, ... as globals), so the
// tests are type-checked against the Workers globals plus these declarations.

declare module "node:test" {
  type Body = () => void | Promise<void>;
  export function describe(name: string, fn: Body): void;
  export function it(name: string, fn: Body): void;
  export function beforeEach(fn: Body): void;
  export function afterEach(fn: Body): void;
}

declare module "node:assert/strict" {
  interface Assert {
    (value: unknown, message?: string): asserts value;
    ok(value: unknown, message?: string): asserts value;
    equal(actual: unknown, expected: unknown, message?: string): void;
    notEqual(actual: unknown, expected: unknown, message?: string): void;
    deepEqual(actual: unknown, expected: unknown, message?: string): void;
    match(value: string, regExp: RegExp, message?: string): void;
    doesNotMatch(value: string, regExp: RegExp, message?: string): void;
    rejects(block: Promise<unknown> | (() => Promise<unknown>), error?: RegExp, message?: string): Promise<void>;
    fail(message?: string): never;
  }
  const assert: Assert;
  export default assert;
}
