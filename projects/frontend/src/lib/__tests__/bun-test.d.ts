declare module "bun:test" {
  export function describe(label: string, fn: () => void | Promise<void>): void;
  export function it(label: string, fn: () => void | Promise<void>): void;
  export function test(label: string, fn: () => void | Promise<void>): void;
  export function beforeEach(fn: () => void | Promise<void>): void;
  export function afterEach(fn: () => void | Promise<void>): void;

  interface Matchers<T> {
    toBe(expected: unknown): void;
    toEqual(expected: unknown): void;
    toStrictEqual(expected: unknown): void;
    toBeNull(): void;
    toBeUndefined(): void;
    toBeDefined(): void;
    toBeTruthy(): void;
    toBeFalsy(): void;
    toContain(item: unknown): void;
    toHaveLength(length: number): void;
    toStartWith(prefix: string): void;
    toBeGreaterThan(n: number): void;
    toBeLessThan(n: number): void;
    toBeGreaterThanOrEqual(n: number): void;
    toBeLessThanOrEqual(n: number): void;
    toMatch(pattern: string | RegExp): void;
    toThrow(expected?: string | RegExp | Error): void;
    rejects: Matchers<T> & {
      toThrow(expected?: string | RegExp | Error): Promise<void>;
    };
    not: Matchers<T>;
  }

  export function expect<T>(actual: T): Matchers<T>;
}
