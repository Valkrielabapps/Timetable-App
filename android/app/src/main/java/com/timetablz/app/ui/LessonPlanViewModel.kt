package com.timetablz.app.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timetablz.app.data.ApiException
import com.timetablz.app.data.AppContainer
import com.timetablz.app.data.LessonPlan
import com.timetablz.app.data.LessonPlanFile
import com.timetablz.app.data.LessonPlanRequest
import com.timetablz.app.data.LessonPlanUpdateRequest
import com.timetablz.app.data.PickedFile
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class LessonPlansUi(
    val plans: List<LessonPlan>? = null,
    val busy: Boolean = false,
    /** Something to tell the person: a failure, or what to try again. */
    val message: String? = null,
)

/**
 * Lesson plans for one page: a teacher's own (`mine`), or everyone's for an
 * admin to review. Saving is several calls (the plan, then each document), so
 * a document that fails to upload doesn't lose the written plan.
 */
class LessonPlansViewModel(private val c: AppContainer) : ViewModel() {
    private val _ui = MutableStateFlow(LessonPlansUi())
    val ui: StateFlow<LessonPlansUi> = _ui.asStateFlow()

    private var schoolId: Int? = null
    private var mine = true

    fun bind(schoolId: Int, mine: Boolean) {
        if (this.schoolId == schoolId && this.mine == mine) return
        this.schoolId = schoolId
        this.mine = mine
        _ui.value = LessonPlansUi()
        refresh()
    }

    fun refresh() {
        val id = schoolId ?: return
        viewModelScope.launch {
            try {
                val list = c.lessonPlans.list(id, mine)
                _ui.update { it.copy(plans = list, message = null) }
            } catch (e: ApiException) {
                _ui.update { it.copy(message = e.message, plans = it.plans ?: emptyList()) }
            }
        }
    }

    fun clearMessage() = _ui.update { it.copy(message = null) }

    /**
     * Hands in a new plan (plan == null) or changes one, taking off [removed]
     * documents and uploading [adding]. [onDone] runs only when all of it went through.
     */
    fun save(
        plan: LessonPlan?, teacherId: Int?, title: String, from: String, to: String, content: String,
        removed: List<LessonPlanFile>, adding: List<PickedFile>, onDone: () -> Unit,
    ) {
        val id = schoolId ?: return
        viewModelScope.launch {
            _ui.update { it.copy(busy = true, message = null) }
            try {
                val saved = if (plan == null) {
                    c.lessonPlans.create(id, LessonPlanRequest(title.trim(), from, to, content, teacherId))
                } else {
                    c.lessonPlans.update(id, plan.id, LessonPlanUpdateRequest(title.trim(), from, to, content))
                }
                removed.forEach { c.lessonPlans.deleteFile(id, saved.id, it.id) }
                val failed = mutableListOf<String>()
                adding.forEach { file ->
                    try {
                        c.lessonPlans.upload(id, saved.id, file)
                    } catch (e: ApiException) {
                        failed += "${file.name} (${e.message})"
                    }
                }
                val list = c.lessonPlans.list(id, mine)
                if (failed.isEmpty()) {
                    _ui.update { it.copy(plans = list, busy = false) }
                    onDone()
                } else {
                    // The plan is saved; only these documents didn't go.
                    _ui.update {
                        it.copy(plans = list, busy = false,
                            message = "Your lesson plan is saved, but ${failed.joinToString("; ")} couldn't be uploaded. Open it and attach those again.")
                    }
                    onDone()
                }
            } catch (e: ApiException) {
                _ui.update { it.copy(busy = false, message = e.message) }
            }
        }
    }

    fun delete(plan: LessonPlan) {
        val id = schoolId ?: return
        viewModelScope.launch {
            try {
                c.lessonPlans.delete(id, plan.id)
                _ui.update { it.copy(plans = it.plans?.filter { p -> p.id != plan.id }, message = null) }
            } catch (e: ApiException) {
                _ui.update { it.copy(message = e.message) }
            }
        }
    }

    /** An admin's verdict: "approve", or "request_changes" with a comment. */
    fun review(plan: LessonPlan, decision: String, comment: String, onDone: () -> Unit) {
        val id = schoolId ?: return
        if (decision == "request_changes" && comment.isBlank()) {
            _ui.update { it.copy(message = "Say what needs to change, so the teacher knows.") }
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(busy = true, message = null) }
            try {
                val updated = c.lessonPlans.review(id, plan.id, decision, comment)
                _ui.update { s -> s.copy(busy = false, plans = s.plans?.map { p -> if (p.id == updated.id) updated else p }) }
                onDone()
            } catch (e: ApiException) {
                _ui.update { it.copy(busy = false, message = e.message) }
            }
        }
    }

    suspend fun download(plan: LessonPlan, file: LessonPlanFile): ByteArray {
        val id = schoolId ?: throw ApiException(-1, "Choose a school first.")
        return c.lessonPlans.download(id, plan.id, file.id)
    }

    fun fail(message: String?) = _ui.update { it.copy(message = message) }
}
