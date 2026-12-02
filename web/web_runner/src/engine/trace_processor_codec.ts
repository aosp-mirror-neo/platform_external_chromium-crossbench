// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The protobuf wire format, as far as Perfetto's Trace Processor RPC needs
 * it, and the decoding of its query results.
 */

import {concatBytes} from '../util/bytes';

function encodeVarint(val: number): number[] {
  const bytes: number[] = [];
  let v = Math.floor(val);
  while (v >= 0x80) {
    bytes.push((v & 0x7f) | 0x80);
    v = Math.floor(v / 128);
  }
  bytes.push(v & 0x7f);
  return bytes;
}

export class ProtoWriter {
  private chunks: Uint8Array[] = [];

  writeTag(fieldNum: number, wireType: number): void {
    this.chunks.push(new Uint8Array(encodeVarint((fieldNum << 3) | wireType)));
  }

  writeVarintField(fieldNum: number, val: number): void {
    this.writeTag(fieldNum, 0);
    this.chunks.push(new Uint8Array(encodeVarint(val)));
  }

  writeBytesField(fieldNum: number, data: Uint8Array): void {
    this.writeTag(fieldNum, 2);
    this.chunks.push(new Uint8Array(encodeVarint(data.length)));
    this.chunks.push(data);
  }

  writeStringField(fieldNum: number, str: string): void {
    const encoded = new TextEncoder().encode(str);
    this.writeBytesField(fieldNum, encoded);
  }

  writeNestedMessage(fieldNum: number, writer: ProtoWriter): void {
    const data = writer.finish();
    this.writeBytesField(fieldNum, data);
  }

  finish(): Uint8Array {
    return concatBytes(this.chunks);
  }
}

export class ProtoReader {
  public buf: Uint8Array;
  public pos = 0;

  constructor(buf: Uint8Array|ArrayBuffer) {
    this.buf = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  }

  hasMore(): boolean {
    return this.pos < this.buf.length;
  }

  readVarint(): number {
    let res = 0;
    let shift = 0;
    while (this.pos < this.buf.length) {
      const b = this.buf[this.pos++];
      res += (b & 0x7f) * (2 ** shift);
      if (!(b & 0x80)) {
        break;
      }
      shift += 7;
    }
    return res;
  }

  readSignedVarint64(): number {
    let raw = 0n;
    let shift = 0n;
    while (this.pos < this.buf.length) {
      const b = this.buf[this.pos++];
      raw |= BigInt(b & 0x7f) << shift;
      if (!(b & 0x80)) {
        break;
      }
      shift += 7n;
    }
    return Number(BigInt.asIntN(64, raw));
  }

  readTag(): {fieldNum: number; wireType: number}|null {
    if (!this.hasMore()) {
      return null;
    }
    const tag = this.readVarint();
    return {fieldNum: tag >>> 3, wireType: tag & 7};
  }

  readBytes(): Uint8Array {
    const len = this.readVarint();
    const sub = this.buf.subarray(this.pos, this.pos + len);
    this.pos += len;
    return sub;
  }

  readString(): string {
    return new TextDecoder().decode(this.readBytes());
  }

  readFloat64(): number {
    const view =
        new DataView(this.buf.buffer, this.buf.byteOffset + this.pos, 8);
    this.pos += 8;
    return view.getFloat64(0, true);
  }

  readPacked<T>(fn: () => T): T[] {
    const len = this.readVarint();
    const endPos = this.pos + len;
    const out: T[] = [];
    while (this.pos < endPos) {
      out.push(fn());
    }
    return out;
  }

  skip(wireType: number): void {
    if (wireType === 0) {
      this.readVarint();
    } else if (wireType === 1) {
      this.pos += 8;
    } else if (wireType === 2) {
      const len = this.readVarint();
      this.pos += len;
    } else if (wireType === 5) {
      this.pos += 4;
    } else {
      throw new Error(`Unsupported protobuf wire type: ${wireType}`);
    }
  }
}

/** A cell of a query result. Blobs are bytes; integers are numbers. */
export type SqlValue = number|string|Uint8Array|null;

export interface QueryResultData {
  columns: string[];
  rows: SqlValue[][];
  error?: string;
}

export function decodeQueryResult(bytes: Uint8Array): QueryResultData {
  const reader = new ProtoReader(bytes);
  const columns: string[] = [];
  let error: string|undefined = undefined;
  const batches: Array<{
    cells: number[]; varintCells: number[]; float64Cells: number[];
    blobCells: Uint8Array[];
    stringCells: string;
    isLastBatch: boolean;
  }> = [];

  while (reader.hasMore()) {
    const tag = reader.readTag();
    if (!tag) {
      break;
    }
    if (tag.fieldNum === 1) {
      columns.push(reader.readString());
    } else if (tag.fieldNum === 2) {
      error = reader.readString();
    } else if (tag.fieldNum === 3) {
      const bReader = new ProtoReader(reader.readBytes());
      const batch = {
        cells: [] as number[],
        varintCells: [] as number[],
        float64Cells: [] as number[],
        blobCells: [] as Uint8Array[],
        stringCells: '',
        isLastBatch: false,
      };
      while (bReader.hasMore()) {
        const bTag = bReader.readTag();
        if (!bTag) {
          break;
        }
        if (bTag.fieldNum === 1) {
          batch.cells.push(...bReader.readPacked(() => bReader.readVarint()));
        } else if (bTag.fieldNum === 2) {
          batch.varintCells.push(
              ...bReader.readPacked(() => bReader.readSignedVarint64()));
        } else if (bTag.fieldNum === 3) {
          batch.float64Cells.push(
              ...bReader.readPacked(() => bReader.readFloat64()));
        } else if (bTag.fieldNum === 4) {
          batch.blobCells.push(bReader.readBytes());
        } else if (bTag.fieldNum === 5) {
          batch.stringCells = bReader.readString();
        } else if (bTag.fieldNum === 6) {
          batch.isLastBatch = Boolean(bReader.readVarint());
        } else {
          bReader.skip(bTag.wireType);
        }
      }
      batches.push(batch);
    } else {
      reader.skip(tag.wireType);
    }
  }

  if (error) {
    return {columns: [], rows: [], error};
  }

  const rows: SqlValue[][] = [];
  const colCount = columns.length;
  let currentRow: SqlValue[] = [];

  for (const batch of batches) {
    const stringList = batch.stringCells ? batch.stringCells.split('\0') : [];
    let vIdx = 0;
    let fIdx = 0;
    let sIdx = 0;
    let bIdx = 0;
    for (const cellType of batch.cells) {
      let val: SqlValue = null;
      if (cellType === 2) {
        val = batch.varintCells[vIdx++];
      } else if (cellType === 3) {
        val = batch.float64Cells[fIdx++];
      } else if (cellType === 4) {
        val = stringList[sIdx++];
      } else if (cellType === 5) {
        val = batch.blobCells[bIdx++];
      }
      currentRow.push(val);
      if (currentRow.length === colCount) {
        rows.push(currentRow);
        currentRow = [];
      }
    }
  }

  return {columns, rows};
}
