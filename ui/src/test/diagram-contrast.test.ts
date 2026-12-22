// SR-602: a box's highlight color never makes its label unreadable on the room's dark theme.
import { describe, expect, it } from 'vitest';
import { readableClassDefs } from '../lib/markdown';

describe('diagram label contrast (SR-602)', () => {
  it('gives a light fill dark text', () => {
    expect(readableClassDefs('    classDef new fill:#fde68a,stroke:#b45309'))
      .toBe('    classDef new fill:#fde68a,stroke:#b45309,color:#1b1917');
  });
  it('gives a dark fill light text, short hex and style lines too', () => {
    expect(readableClassDefs('style A fill:#123')).toBe('style A fill:#123,color:#ede7df');
  });
  it('uses black or white when the room colors cannot reach 4.5:1', () => {
    expect(readableClassDefs('classDef new fill:#777;\nstyle A fill:#707070;'))
      .toBe('classDef new fill:#777,color:#000;\nstyle A fill:#707070,color:#fff;');
  });
  it('keeps a text color the author chose, and lines with no fill', () => {
    const src = 'flowchart LR\n  classDef a fill:#fff,color:#000\n  classDef b stroke:#f00\n  A-->B';
    expect(readableClassDefs(src)).toBe(src);
  });
});
