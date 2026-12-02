// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Pure TypeScript HJSON parser (https://hjson.github.io/).
 * Supports comments (#, //, /* * /), optional commas, unquoted keys,
 * multiline (''') strings, and quoteless string values without dynamic eval.
 */

const PUNCTUATORS = new Set(['{', '}', '[', ']', ',', ':']);

class HjsonScanner {
  private pos = 0;
  private readonly len: number;

  constructor(private readonly text: string) {
    this.len = text.length;
  }

  parseRoot(): unknown {
    this.skipWhitespaceAndComments();
    if (this.pos >= this.len) {
      throw new Error('Unexpected end of HJSON input.');
    }
    const ch = this.text[this.pos];
    if (ch === '{') {
      const obj = this.parseObject();
      this.skipWhitespaceAndComments();
      return obj;
    }
    if (ch === '[') {
      const arr = this.parseArray();
      this.skipWhitespaceAndComments();
      return arr;
    }
    // Root braceless object fallback.
    return this.parseObjectBody(false);
  }

  private peek(offset = 0): string {
    return this.text[this.pos + offset] ?? '';
  }

  private skipWhitespaceAndComments(): void {
    while (this.pos < this.len) {
      const ch = this.text[this.pos];
      if (ch === ' ' || ch === '\t' || ch === '\r' || ch === '\n') {
        this.pos++;
        continue;
      }
      if (ch === '#') {
        this.skipToEndOfLine();
        continue;
      }
      if (ch === '/' && this.peek(1) === '/') {
        this.pos += 2;
        this.skipToEndOfLine();
        continue;
      }
      if (ch === '/' && this.peek(1) === '*') {
        this.pos += 2;
        const closeIdx = this.text.indexOf('*/', this.pos);
        if (closeIdx === -1) {
          throw new Error('Unterminated block comment in HJSON.');
        }
        this.pos = closeIdx + 2;
        continue;
      }
      break;
    }
  }

  private skipToEndOfLine(): void {
    while (this.pos < this.len && this.text[this.pos] !== '\n') {
      this.pos++;
    }
  }

  private parseValue(): unknown {
    this.skipWhitespaceAndComments();
    if (this.pos >= this.len) {
      throw new Error('Unexpected end of input while parsing HJSON value.');
    }
    const ch = this.text[this.pos];
    if (ch === '{') {
      return this.parseObject();
    }
    if (ch === '[') {
      return this.parseArray();
    }
    if (ch === '"' || ch === '\'') {
      if (ch === '\'' && this.peek(1) === '\'' && this.peek(2) === '\'') {
        return this.parseMultilineString();
      }
      return this.parseQuotedString(ch);
    }
    return this.parseQuotelessOrLiteral();
  }

  private parseObject(): Record<string, unknown> {
    this.pos++;  // Consume '{'.
    return this.parseObjectBody(true);
  }

  private parseObjectBody(expectClosingBrace: boolean):
      Record<string, unknown> {
    const result: Record<string, unknown> = {};
    while (true) {
      this.skipWhitespaceAndComments();
      if (this.pos >= this.len) {
        if (expectClosingBrace) {
          throw new Error('Unterminated object in HJSON.');
        }
        return result;
      }
      if (expectClosingBrace && this.text[this.pos] === '}') {
        this.pos++;
        return result;
      }
      if (this.text[this.pos] === ',') {
        this.pos++;
        continue;
      }
      const key = this.parseKeyName();
      this.skipWhitespaceAndComments();
      if (this.text[this.pos] !== ':') {
        throw new Error(`Expected ':' after key "${key}" in HJSON.`);
      }
      this.pos++;  // Consume ':'.
      const value = this.parseValue();
      result[key] = value;
      this.skipWhitespaceAndComments();
      if (this.pos < this.len && this.text[this.pos] === ',') {
        this.pos++;
      }
    }
  }

  private parseKeyName(): string {
    const ch = this.text[this.pos];
    if (ch === '"' || ch === '\'') {
      return this.parseQuotedString(ch);
    }
    const start = this.pos;
    while (this.pos < this.len) {
      const c = this.text[this.pos];
      if (c === ':' || c === ' ' || c === '\t' || c === '\r' || c === '\n' ||
          PUNCTUATORS.has(c)) {
        break;
      }
      this.pos++;
    }
    const key = this.text.slice(start, this.pos).trim();
    if (!key) {
      throw new Error(`Empty object key in HJSON at offset ${start}.`);
    }
    return key;
  }

  private parseArray(): unknown[] {
    this.pos++;  // Consume '['.
    const items: unknown[] = [];
    while (true) {
      this.skipWhitespaceAndComments();
      if (this.pos >= this.len) {
        throw new Error('Unterminated array in HJSON.');
      }
      if (this.text[this.pos] === ']') {
        this.pos++;
        return items;
      }
      if (this.text[this.pos] === ',') {
        this.pos++;
        continue;
      }
      items.push(this.parseValue());
      this.skipWhitespaceAndComments();
      if (this.pos < this.len && this.text[this.pos] === ',') {
        this.pos++;
      }
    }
  }

  private parseQuotedString(quote: string): string {
    this.pos++;  // Consume opening quote.
    let out = '';
    while (this.pos < this.len) {
      const ch = this.text[this.pos++];
      if (ch === quote) {
        return out;
      }
      if (ch === '\\') {
        if (this.pos >= this.len) {
          throw new Error('Unterminated escape sequence in HJSON string.');
        }
        const esc = this.text[this.pos++];
        if (esc === 'u') {
          const hex = this.text.slice(this.pos, this.pos + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) {
            throw new Error(`Invalid unicode escape \\u${hex} in HJSON.`);
          }
          this.pos += 4;
          out += String.fromCharCode(parseInt(hex, 16));
        } else {
          const mapped: Record<string, string> = {
            b: '\b',
            f: '\f',
            n: '\n',
            r: '\r',
            t: '\t',
          };
          out += mapped[esc] ?? esc;
        }
      } else {
        out += ch;
      }
    }
    throw new Error('Unterminated quoted string in HJSON.');
  }

  private parseMultilineString(): string {
    // Count indentation of the opening '''.
    let lineStart = this.pos - 1;
    while (lineStart >= 0 && this.text[lineStart] !== '\n') {
      lineStart--;
    }
    const indent = this.pos - (lineStart + 1);
    this.pos += 3;  // Consume '''.

    const endIdx = this.text.indexOf('\'\'\'', this.pos);
    if (endIdx === -1) {
      throw new Error('Unterminated multiline string (\'\'\') in HJSON.');
    }
    const raw = this.text.slice(this.pos, endIdx).replace(/\r\n/g, '\n');
    this.pos = endIdx + 3;

    const lines = raw.split('\n');
    if (lines.length > 0 && lines[0].trim() === '') {
      lines.shift();
    }
    if (lines.length > 0 && lines[lines.length - 1].trim() === '') {
      lines.pop();
    }
    return lines
        .map((line) => {
          let strip = 0;
          while (strip < indent && strip < line.length &&
                 (line[strip] === ' ' || line[strip] === '\t')) {
            strip++;
          }
          return line.slice(strip);
        })
        .join('\n');
  }

  private parseQuotelessOrLiteral(): unknown {
    const start = this.pos;
    // Check if the token ends before a punctuator or newline.
    let idx = start;
    while (idx < this.len) {
      const c = this.text[idx];
      if (c === '\n' || c === '\r') {
        break;
      }
      if (PUNCTUATORS.has(c)) {
        break;
      }
      if (c === '#' ||
          (c === '/' &&
           (this.text[idx + 1] === '/' || this.text[idx + 1] === '*'))) {
        break;
      }
      idx++;
    }
    const candidate = this.text.slice(start, idx).trim();
    if (candidate === 'true') {
      this.pos = idx;
      return true;
    }
    if (candidate === 'false') {
      this.pos = idx;
      return false;
    }
    if (candidate === 'null') {
      this.pos = idx;
      return null;
    }
    if (/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(candidate)) {
      this.pos = idx;
      return Number(candidate);
    }

    // In HJSON, a quoteless string extends to the end of the line.
    let lineEnd = start;
    while (lineEnd < this.len && this.text[lineEnd] !== '\n' &&
           this.text[lineEnd] !== '\r') {
      lineEnd++;
    }
    const rawLine = this.text.slice(start, lineEnd).trimEnd();
    this.pos = lineEnd;
    return rawLine;
  }
}

export function parseHjsonObject(text: string): unknown {
  const scanner = new HjsonScanner(text);
  return scanner.parseRoot();
}

export function parseHjsonToJsonString(text: string): string {
  return JSON.stringify(parseHjsonObject(text));
}
