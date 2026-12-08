import MarkdownIt from 'markdown-it';
import { slugifyHeading } from '../api/client';

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
});

// Add deterministic slugified id to h1/h2/h3 for citation anchor jump & highlight
const defaultHeadingOpen =
  md.renderer.rules.heading_open ||
  ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));

md.renderer.rules.heading_open = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const next = tokens[idx + 1];
  if (next && next.type === 'inline') {
    token.attrSet('id', slugifyHeading(next.content));
  }
  return defaultHeadingOpen(tokens, idx, options, env, self);
};

// 墨色代码块：语言标签 + 一键复制（结构保持 [header>button] + pre，供复制逻辑定位）
md.renderer.rules.fence = (tokens, idx) => {
  const token = tokens[idx];
  const lang = token.info.trim() || 'code';
  const code = escapeHtml(token.content.replace(/\n$/, ''));
  return `
    <figure class="my-6 overflow-hidden rounded-lg border border-line">
      <figcaption class="flex items-center justify-between px-4 py-2 bg-paper-2 border-b border-line text-[11px] text-ink-3">
        <span class="font-mono uppercase tracking-[0.14em]">${escapeHtml(lang)}</span>
        <button type="button" data-copy-code class="hover:text-vermilion transition-colors cursor-pointer">复制代码</button>
      </figcaption>
      <pre class="p-4 overflow-x-auto bg-[#1c1a16] text-[#efebe2] text-[13.5px] leading-[1.75]"><code>${code}</code></pre>
    </figure>
  `;
};

const compactMd = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
});

export function renderArticleMarkdown(content: string): string {
  return md.render(content || '');
}

export function renderChatMarkdown(content: string): string {
  return compactMd.render(content || '');
}
