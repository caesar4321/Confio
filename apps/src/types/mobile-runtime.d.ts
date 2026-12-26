// App bootstrap provides Buffer on Hermes, without the rest of the Node runtime.
declare var Buffer: typeof import('buffer').Buffer;
type Buffer = import('buffer').Buffer;
declare var global: typeof globalThis;
declare module 'base-64' {
  export function encode(value: string): string;
  export function decode(value: string): string;
}
declare module 'crypto-js' {
  interface WordArray { toString(encoder?: object): string }
  export function SHA256(value: string): WordArray;
  export const enc: {Utf8: object};
  export const AES: {
    encrypt(data: string, key: string): {toString(): string};
    decrypt(ciphertext: string, key: string): WordArray;
  };
}
