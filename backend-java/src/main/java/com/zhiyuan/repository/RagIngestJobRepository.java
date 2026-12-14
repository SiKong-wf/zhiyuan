package com.zhiyuan.repository;

import com.zhiyuan.entity.RagIngestJob;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface RagIngestJobRepository extends JpaRepository<RagIngestJob, Long> {
    List<RagIngestJob> findTop20ByOrderByCreatedAtDesc();
    List<RagIngestJob> findTop20ByParentJobIdIsNullOrderByCreatedAtDesc();
    List<RagIngestJob> findByParentJobIdOrderByIdAsc(Long parentJobId);
}
