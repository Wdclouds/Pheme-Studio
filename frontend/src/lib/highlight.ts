/**
 * 违规引文的源文本标记逻辑。
 *
 * 单独抽出来（不依赖 React）有两个原因：
 * 1. 这段逻辑有真实的边界情况——长短引文包含、重复出现、跨行——需要能被
 *    独立跑测试，而不是只能在页面里肉眼看；
 * 2. `ArticleMarkdown` 只负责「把标记渲染成 `<mark>`」，渲染与标记分离。
 *
 * 标记用 `〔〔PHEME_HL〔 ... 〕PHEME_HL〕〕` 而不是 `<mark>`：Markdown 会把裸
 * HTML 当文本转义，自定义标记只影响文本内容，不破坏语法解析。
 */

export const OPEN = "〔〔PHEME_HL〔";
export const CLOSE = "〕PHEME_HL〕〕";

export interface MarkedSegment {
  text: string;
  marked: boolean;
}

/** 把文本切成「已标记 / 未标记」交替的片段。 */
export function splitMarkedSegments(source: string): MarkedSegment[] {
  const out: MarkedSegment[] = [];
  let rest = source;
  while (rest.length > 0) {
    const start = rest.indexOf(OPEN);
    if (start === -1) {
      out.push({ text: rest, marked: false });
      break;
    }
    const end = rest.indexOf(CLOSE, start);
    if (end === -1) {
      // 落单的开标记：当普通文本处理，避免后面的内容被整段吞掉
      out.push({ text: rest, marked: false });
      break;
    }
    if (start > 0) out.push({ text: rest.slice(0, start), marked: false });
    out.push({ text: rest.slice(start, end + CLOSE.length), marked: true });
    rest = rest.slice(end + CLOSE.length);
  }
  return out;
}

/**
 * 在源文本里给引文加标记。
 *
 * **只替换尚未落在标记区间内的纯文本**。如果直接对整串做
 * `split(quote).join(...)`，当审校同时给出「全球首创」和「全球首创、唯一可靠」
 * 这种长短包含关系的引文时，已经包好的标记会被再次切开，`PHEME_HL`
 * 占位符就会漏到页面上。
 *
 * 做法：先把原文按已有的 OPEN…CLOSE 区间切成段落，每个引文只作用于「未标记」
 * 段落；长引文优先排序，短引文自然只落在剩余文本里。
 */
export function markQuotes(markdown: string, quotes: string[]): string {
  const unique = [...new Set(quotes.filter((q) => q && q.trim().length > 0))].sort(
    (a, b) => b.length - a.length,
  );
  if (unique.length === 0) return markdown;

  let segments = splitMarkedSegments(markdown);

  for (const quote of unique) {
    const next: MarkedSegment[] = [];
    for (const seg of segments) {
      // 已标记的段整段跳过——这正是修掉嵌套 Bug 的地方
      if (seg.marked || !seg.text.includes(quote)) {
        next.push(seg);
        continue;
      }
      const pieces = seg.text.split(quote);
      pieces.forEach((piece, i) => {
        if (piece) next.push({ text: piece, marked: false });
        if (i < pieces.length - 1) {
          next.push({ text: `${OPEN}${quote}${CLOSE}`, marked: true });
        }
      });
    }
    segments = next;
  }

  return segments.map((s) => s.text).join("");
}
