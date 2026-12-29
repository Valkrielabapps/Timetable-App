package com.timetablz.app

import com.timetablz.app.data.LessonPlan
import com.timetablz.app.data.LessonPlanRequest
import com.timetablz.app.data.LessonPlanRules
import com.timetablz.app.data.Network
import kotlinx.serialization.builtins.ListSerializer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Lesson plans: the backend's JSON read in, the rules a plan and its documents must meet, and the week it covers. */
class LessonPlanTest {
    private val json = Network.json

    @Test
    fun readsPlansAsTheBackendSendsThem() {
        val plans = json.decodeFromString(ListSerializer(LessonPlan.serializer()), """
            [{"id":4,"school_id":1,"teacher_id":10,"teacher_name":"Mrs. Rao","title":"Fractions","date_from":"2026-12-14",
              "date_to":"2026-12-18","content":"Mon: halves","status":"changes_requested","reviewer_comment":"Add homework",
              "reviewed_by_name":"Admin","reviewed_at":"2026-12-15T10:00:00","created_at":"2026-12-14T09:00:00",
              "updated_at":"2026-12-15T10:00:00","is_mine":true,
              "files":[{"id":7,"filename":"plan.pdf","content_type":"application/pdf","size_bytes":2048,"created_at":"2026-12-14T09:01:00"}]}]""")
        val p = plans.single()
        assertEquals("Fractions", p.title)
        assertEquals("2026-12-14", p.dateFrom)
        assertEquals("Add homework", p.reviewerComment)
        assertEquals(LessonPlanRules.CHANGES, p.status)
        assertTrue(p.isMine)
        assertEquals("plan.pdf", p.files.single().filename)
        assertEquals(2048L, p.files.single().sizeBytes)
    }

    @Test
    fun readsAPlanWithNoWrittenPartAndNoReview() {
        val p = json.decodeFromString(LessonPlan.serializer(), """
            {"id":5,"teacher_id":null,"teacher_name":"Mr. Khan","title":"Week 3","date_from":"2026-12-14","date_to":"2026-12-14",
             "content":null,"status":"submitted","reviewer_comment":null,"reviewed_by_name":null,"reviewed_at":null,"files":[]}""")
        assertNull(p.content)
        assertNull(p.teacherId)
        assertNull(p.reviewedAt)
        assertFalse(p.isMine)
    }

    @Test
    fun writesTheRequestWithTheBackendsFieldNames() {
        val body = json.encodeToString(LessonPlanRequest.serializer(), LessonPlanRequest("Fractions", "2026-12-14", "2026-12-18", "Mon", 10))
        assertTrue(body.contains("\"date_from\":\"2026-12-14\""))
        assertTrue(body.contains("\"date_to\":\"2026-12-18\""))
        assertTrue(body.contains("\"teacher_id\":10"))
    }

    @Test
    fun namesEachStatus() {
        assertEquals("Waiting for review", LessonPlanRules.statusLabel("submitted"))
        assertEquals("Approved", LessonPlanRules.statusLabel("approved"))
        assertEquals("Changes asked for", LessonPlanRules.statusLabel("changes_requested"))
    }

    @Test
    fun acceptsOfficeFilesPdfsPicturesAndTextOnly() {
        listOf("a.pdf", "a.DOCX", "a.xlsx", "a.pptx", "a.png", "a.jpeg", "a.txt").forEach {
            assertNull(it, LessonPlanRules.fileProblem(it, 1000, 0))
        }
        assertTrue(LessonPlanRules.fileProblem("virus.exe", 1000, 0)!!.contains("use Word"))
        assertTrue(LessonPlanRules.fileProblem("page.html", 1000, 0)!!.contains("use Word"))
        assertTrue(LessonPlanRules.fileProblem("noextension", 1000, 0)!!.contains("use Word"))
    }

    @Test
    fun refusesEmptyOversizedAndTooManyFiles() {
        assertTrue(LessonPlanRules.fileProblem("a.pdf", 0, 0)!!.contains("empty"))
        assertTrue(LessonPlanRules.fileProblem("a.pdf", 16L * 1024 * 1024, 0)!!.contains("over 15 MB"))
        assertTrue(LessonPlanRules.fileProblem("a.pdf", 1000, 5)!!.contains("up to 5"))
        assertNull(LessonPlanRules.fileProblem("a.pdf", 1000, 4))
    }

    @Test
    fun checksTheFormBeforeSending() {
        assertNull(LessonPlanRules.problem("T", "2026-12-14", "2026-12-14", "text", 0))
        assertTrue(LessonPlanRules.problem(" ", "2026-12-14", "2026-12-14", "text", 0)!!.contains("title"))
        assertTrue(LessonPlanRules.problem("T", "2026-12-14", "2026-12-01", "text", 0)!!.contains("end before"))
        assertTrue(LessonPlanRules.problem("T", "2026-12-14", "2026-12-14", " ", 0)!!.contains("Write the plan"))
        assertNull(LessonPlanRules.problem("T", "2026-12-14", "2026-12-14", "", 1))
    }

    @Test
    fun findsTheMondayToFridayOfAnyDay() {
        val week = "2026-12-14" to "2026-12-18"
        assertEquals(week, LessonPlanRules.weekOf("2026-12-16")) // Wednesday
        assertEquals(week, LessonPlanRules.weekOf("2026-12-14")) // Monday
        assertEquals(week, LessonPlanRules.weekOf("2026-12-20")) // Sunday
    }

    @Test
    fun writesSizes() {
        assertEquals("500 B", LessonPlanRules.size(500))
        assertEquals("2 KB", LessonPlanRules.size(2048))
        assertEquals("3.0 MB", LessonPlanRules.size(3L * 1024 * 1024))
    }

    @Test
    fun countsPlansByStatus() {
        fun plan(id: Int, status: String) = LessonPlan(id = id, title = "t", dateFrom = "2026-12-14", dateTo = "2026-12-14", status = status)
        val plans = listOf(plan(1, "submitted"), plan(2, "submitted"), plan(3, "approved"))
        assertEquals(2, LessonPlanRules.count(plans, "submitted"))
        assertEquals(1, LessonPlanRules.count(plans, "approved"))
        assertEquals(3, LessonPlanRules.count(plans, null))
    }
}
