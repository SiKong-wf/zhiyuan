from app.rag.chunker import chunk_markdown, tokenize_for_tsv
from app.rag.retriever import _assemble_window_text, _dedup_overlap


def test_tokenize_for_tsv_filters_stopwords_and_keeps_code_terms():
    tokens = tokenize_for_tsv("请问为什么 Redis 的 RBloomFilter 布隆过滤器能防穿透？")
    assert "请问" not in tokens.split()
    assert "为什么" not in tokens.split()
    assert "redis" in tokens
    assert "rbloomfilter" in tokens


def test_chunk_markdown_preserves_fenced_code_block_and_monotonic_index():
    md = """# 缓存穿透治理

布隆过滤器在查询缓存前先做存在性判断，拦截绝大多数不存在的 Key。

```java
RBloomFilter<String> bloom = redisson.getBloomFilter("course:bloom");
bloom.tryInit(100000L, 0.01);
bloom.add("course:101");
```

## 逻辑过期

热点 Key 不设置物理 TTL，而是内置 expireTime 字段异步重建。
"""
    chunks = chunk_markdown("Redis 实战", "第 1 章", "缓存三大问题", md)
    assert len(chunks) >= 2
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))

    # Ensure fenced code block is not split in half across chunks
    code_chunks = [c for c in chunks if "RBloomFilter" in c.content]
    assert len(code_chunks) == 1
    assert "bloom.add(\"course:101\")" in code_chunks[0].content


def test_sentence_window_dedup_and_stitch():
    prev = "这是一段用于测试窗口拼接的文本，包含末尾重叠片段AABBCCDD。"
    nxt = "末尾重叠片段AABBCCDD。接下来是新的正文内容。"
    cleaned = _dedup_overlap(prev, nxt)
    assert cleaned.startswith("接下来是新的正文内容")

    neighbors = [
        {
            "chunk_index": 0,
            "section_title": "第一节",
            "content": "【课程 > 章 > 节 > 第一节】\n第一段完整内容末尾重叠片段AABBCCDD。",
        },
        {
            "chunk_index": 1,
            "section_title": "第一节",
            "content": "【课程 > 章 > 节 > 第一节】\n末尾重叠片段AABBCCDD。第二段紧接着展开。",
        },
        {
            "chunk_index": 2,
            "section_title": "第二节",
            "content": "【课程 > 章 > 节 > 第二节】\n进入新的小节讲解。",
        },
    ]
    stitched = _assemble_window_text(neighbors)
    assert stitched.startswith("【课程 > 章 > 节 > 第一节】")
    assert stitched.count("末尾重叠片段AABBCCDD。") == 1
    assert "### 第二节\n进入新的小节讲解。" in stitched
