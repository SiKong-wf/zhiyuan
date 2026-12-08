package com.zhiyuan.controller;

import com.zhiyuan.entity.UserStudyNote;
import com.zhiyuan.service.StudyNoteService;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/notes")
public class StudyNoteController {

    private final StudyNoteService noteService;

    public StudyNoteController(StudyNoteService noteService) {
        this.noteService = noteService;
    }

    @GetMapping
    public List<UserStudyNote> listNotes(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @RequestParam(required = false) Long lessonId
    ) {
        return noteService.listNotes(userId, lessonId);
    }

    @PostMapping
    public UserStudyNote createNote(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @RequestBody Map<String, Object> body
    ) {
        Long courseId = Long.valueOf(String.valueOf(body.get("courseId")));
        Long lessonId = Long.valueOf(String.valueOf(body.get("lessonId")));
        String noteType = body.get("noteType") != null ? String.valueOf(body.get("noteType")) : "NOTE";
        String title = body.get("title") != null ? String.valueOf(body.get("title")) : "学习笔记";
        String content = body.get("content") != null ? String.valueOf(body.get("content")) : "";
        return noteService.createNote(userId, courseId, lessonId, noteType, title, content);
    }

    @DeleteMapping("/{noteId}")
    public Map<String, Object> deleteNote(
            @RequestHeader(value = "X-User-Id", defaultValue = "1001") Long userId,
            @PathVariable Long noteId
    ) {
        return noteService.deleteNote(userId, noteId);
    }
}
