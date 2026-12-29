package com.timetablz.app.data

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.File

// Lesson plans: written or uploaded by a teacher, approved by an admin. The
// website's backend (app/routers/lesson_plans.py) does the work; a teacher
// gets only their own plans, an admin gets everyone's.

@Serializable
data class LessonPlanFile(
    val id: Int,
    val filename: String,
    @SerialName("content_type") val contentType: String = "",
    @SerialName("size_bytes") val sizeBytes: Long = 0,
)

@Serializable
data class LessonPlan(
    val id: Int,
    @SerialName("teacher_id") val teacherId: Int? = null,
    @SerialName("teacher_name") val teacherName: String = "",
    val title: String,
    @SerialName("date_from") val dateFrom: String,
    @SerialName("date_to") val dateTo: String,
    val content: String? = null,
    val status: String = "submitted",
    @SerialName("reviewer_comment") val reviewerComment: String? = null,
    @SerialName("reviewed_by_name") val reviewedByName: String? = null,
    @SerialName("reviewed_at") val reviewedAt: String? = null,
    val files: List<LessonPlanFile> = emptyList(),
    @SerialName("is_mine") val isMine: Boolean = false,
)

@Serializable
data class LessonPlanRequest(
    val title: String,
    @SerialName("date_from") val dateFrom: String,
    @SerialName("date_to") val dateTo: String,
    val content: String,
    @SerialName("teacher_id") val teacherId: Int? = null,
)

@Serializable
data class LessonPlanUpdateRequest(
    val title: String,
    @SerialName("date_from") val dateFrom: String,
    @SerialName("date_to") val dateTo: String,
    val content: String,
)

@Serializable data class ReviewRequest(val decision: String, val comment: String? = null)

/** A document chosen from the phone, read and ready to send. */
class PickedFile(val name: String, val mime: String, val bytes: ByteArray)

/** The plain rules: what a status reads as, how a range is written, which documents are accepted. */
object LessonPlanRules {
    const val MAX_FILES = 5
    const val MAX_FILE_MB = 15
    val fileTypes = setOf("pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "png", "jpg", "jpeg")

    const val SUBMITTED = "submitted"
    const val APPROVED = "approved"
    const val CHANGES = "changes_requested"

    fun statusLabel(status: String) = when (status) {
        SUBMITTED -> "Waiting for review"
        APPROVED -> "Approved"
        CHANGES -> "Changes asked for"
        else -> status
    }

    /** "Friday, 13 Nov" for one day, "Mon 14 Dec to Fri 18 Dec" for a stretch. */
    fun range(from: String, to: String): String =
        if (to.isEmpty() || to == from) Dates.pretty(from) else "${short(from)} to ${short(to)}"

    private fun short(date: String) = "${Dates.dayShort[Dates.weekday(date)]} ${Dates.pretty(date).substringAfter(", ")}"

    /** Monday to Friday of the week a date falls in. */
    fun weekOf(date: String): Pair<String, String> {
        val monday = Dates.add(date, -Dates.weekday(date))
        return monday to Dates.add(monday, 4)
    }

    fun size(bytes: Long): String = when {
        bytes < 1024 -> "$bytes B"
        bytes < 1024 * 1024 -> "${bytes / 1024} KB"
        else -> "%.1f MB".format(java.util.Locale.US, bytes / (1024.0 * 1024.0))
    }

    /** Why a document can't be attached, or null if it can. `taken` = documents the plan already holds. */
    fun fileProblem(name: String, size: Long, taken: Int): String? {
        val ext = name.substringAfterLast('.', "").lowercase()
        return when {
            ext !in fileTypes -> "$name: use Word, Excel, PowerPoint, PDF, a picture or a text file."
            size == 0L -> "$name is empty."
            size > MAX_FILE_MB * 1024L * 1024L -> "$name is over $MAX_FILE_MB MB."
            taken >= MAX_FILES -> "A lesson plan can have up to $MAX_FILES documents."
            else -> null
        }
    }

    /** The form's own checks before anything is sent. */
    fun problem(title: String, from: String, to: String, content: String, documents: Int): String? = when {
        title.isBlank() -> "Give the lesson plan a title."
        to < from -> "The plan can't end before it starts."
        content.isBlank() && documents == 0 -> "Write the plan, or attach a document."
        else -> null
    }

    fun count(plans: List<LessonPlan>, status: String?) = plans.count { status == null || it.status == status }
}

/** Lesson plans, and their documents, over the API. */
class LessonPlanRepository(private val api: TimetablzApi) {
    suspend fun list(schoolId: Int, mine: Boolean): List<LessonPlan> = apiCall { api.lessonPlans(schoolId, mine) }

    suspend fun create(schoolId: Int, body: LessonPlanRequest): LessonPlan = apiCall { api.createLessonPlan(schoolId, body) }

    suspend fun update(schoolId: Int, planId: Int, body: LessonPlanUpdateRequest): LessonPlan =
        apiCall { api.updateLessonPlan(schoolId, planId, body) }

    suspend fun delete(schoolId: Int, planId: Int) {
        apiCall { api.deleteLessonPlan(schoolId, planId) }
    }

    suspend fun upload(schoolId: Int, planId: Int, file: PickedFile): LessonPlanFile {
        val body = file.bytes.toRequestBody(file.mime.toMediaTypeOrNull())
        val part = MultipartBody.Part.createFormData("file", file.name, body)
        return apiCall { api.uploadLessonPlanFile(schoolId, planId, part) }
    }

    suspend fun deleteFile(schoolId: Int, planId: Int, fileId: Int) {
        apiCall { api.deleteLessonPlanFile(schoolId, planId, fileId) }
    }

    suspend fun download(schoolId: Int, planId: Int, fileId: Int): ByteArray = apiCall {
        withContext(Dispatchers.IO) { api.downloadLessonPlanFile(schoolId, planId, fileId).use { it.bytes() } }
    }

    suspend fun review(schoolId: Int, planId: Int, decision: String, comment: String?): LessonPlan =
        apiCall { api.reviewLessonPlan(schoolId, planId, ReviewRequest(decision, comment?.trim()?.ifEmpty { null })) }
}

/** Opens a downloaded document in whichever app on the phone can show it. */
object LessonPlanFiles {
    /** Returns a message if it couldn't be opened, else null. */
    suspend fun open(context: Context, file: LessonPlanFile, bytes: ByteArray): String? {
        val saved = withContext(Dispatchers.IO) {
            val dir = File(context.cacheDir, "lesson-plans").apply { mkdirs() }
            // A name that can't climb out of the folder.
            File(dir, file.filename.substringAfterLast('/').substringAfterLast('\\').ifEmpty { "document" }).also { it.writeBytes(bytes) }
        }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", saved)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, file.contentType.ifEmpty { "*/*" })
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return try {
            context.startActivity(intent)
            null
        } catch (e: ActivityNotFoundException) {
            "No app on this phone can open ${file.filename}."
        }
    }
}
