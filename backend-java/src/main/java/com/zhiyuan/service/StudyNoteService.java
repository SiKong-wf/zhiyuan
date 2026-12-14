package com.zhiyuan.service;

import com.zhiyuan.entity.UserStudyNote;
import com.zhiyuan.repository.UserStudyNoteRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

@Service
public class StudyNoteService {
    private static final Logger log = LoggerFactory.getLogger(StudyNoteService.class);

    private final UserStudyNoteRepository noteRepository;
    private final OutboxService outboxService;

    @Value("${zhiyuan.rabbit.exchange}")
    private String ragExchange;

    @Value("${zhiyuan.rabbit.routing-key-note-updated}")
    private String noteUpdatedRoutingKey;

    @Value("${zhiyuan.rabbit.routing-key-note-deleted}")
    private String noteDeletedRoutingKey;

    public StudyNoteService(UserStudyNoteRepository noteRepository, OutboxService outboxService) {
        this.noteRepository = noteRepository;
        this.outboxService = outboxService;
    }

    public List<UserStudyNote> listNotes(Long userId, Long lessonId) {
        if (lessonId != null) {
            return noteRepository.findByUserIdAndLessonIdOrderByCreatedAtDesc(userId, lessonId);
        }
        return noteRepository.findByUserIdOrderByCreatedAtDesc(userId);
    }

    @Transactional
    public UserStudyNote createNote(Long userId, Long courseId, Long lessonId, String noteType, String title, String content) {
        UserStudyNote note = new UserStudyNote();
        note.setUserId(userId);
        note.setCourseId(courseId);
        note.setLessonId(lessonId);
        note.setNoteType(noteType != null && !noteType.isBlank() ? noteType : "NOTE");
        note.setTitle(title != null && !title.isBlank() ? title.trim() : "学习笔记");
        note.setContent(content != null ? content.trim() : "");
        note.setSynced(false);
        note.setCreatedAt(OffsetDateTime.now());
        note.setUpdatedAt(OffsetDateTime.now());
        UserStudyNote saved = noteRepository.save(note);

        outboxService.enqueueAndTryPublish(
                ragExchange,
                noteUpdatedRoutingKey,
                "STUDY_NOTE",
                saved.getId(),
                Map.of(
                        "event", "user.note.updated",
                        "noteId", saved.getId(),
                        "userId", userId
                )
        );
        log.info("Enqueued outbox user.note.updated noteId={} userId={}", saved.getId(), userId);
        return saved;
    }

    @Transactional
    public Map<String, Object> deleteNote(Long userId, Long noteId) {
        UserStudyNote note = noteRepository.findById(noteId)
                .orElseThrow(() -> new IllegalArgumentException("Note not found: " + noteId));
        if (!note.getUserId().equals(userId)) {
            throw new IllegalArgumentException("Forbidden: note belongs to another user");
        }
        noteRepository.delete(note);

        outboxService.enqueueAndTryPublish(
                ragExchange,
                noteDeletedRoutingKey,
                "STUDY_NOTE",
                noteId,
                Map.of(
                        "event", "user.note.deleted",
                        "noteId", noteId,
                        "userId", userId
                )
        );
        return Map.of("deleted", true, "noteId", noteId);
    }
}
