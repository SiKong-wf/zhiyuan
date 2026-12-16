package com.zhiyuan.controller;

import com.zhiyuan.dto.NoteDtos.CreateNoteRequest;
import com.zhiyuan.entity.UserStudyNote;
import com.zhiyuan.security.AuthenticatedUser;
import com.zhiyuan.service.StudyNoteService;
import jakarta.validation.Valid;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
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
            @AuthenticationPrincipal AuthenticatedUser user,
            @RequestParam(required = false) Long lessonId
    ) {
        return noteService.listNotes(user.userId(), lessonId);
    }

    @PostMapping
    public UserStudyNote createNote(
            @AuthenticationPrincipal AuthenticatedUser user,
            @Valid @RequestBody CreateNoteRequest body
    ) {
        return noteService.createNote(
                user.userId(),
                body.courseId(),
                body.lessonId(),
                body.noteType() != null ? body.noteType() : "NOTE",
                body.title() != null ? body.title() : "学习笔记",
                body.content()
        );
    }

    @DeleteMapping("/{noteId}")
    public Map<String, Object> deleteNote(
            @AuthenticationPrincipal AuthenticatedUser user,
            @PathVariable Long noteId
    ) {
        return noteService.deleteNote(user.userId(), noteId);
    }
}
