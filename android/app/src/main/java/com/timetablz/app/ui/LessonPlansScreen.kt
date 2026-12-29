package com.timetablz.app.ui

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.timetablz.app.data.ApiException
import com.timetablz.app.data.Dates
import com.timetablz.app.data.LessonPlan
import com.timetablz.app.data.LessonPlanFile
import com.timetablz.app.data.LessonPlanFiles
import com.timetablz.app.data.LessonPlanRules
import com.timetablz.app.data.PickedFile
import com.timetablz.app.data.SchoolData
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * My lesson plans: hand one in for the day or the week - written in the app,
 * or as documents (Word, Excel, PDF...) - see whether it's been approved, read
 * what the admin asked to change, and change or remove it.
 */
@Composable
fun LessonPlansScreen(
    session: SessionViewModel,
    data: SchoolData,
    onOpenSettings: () -> Unit,
    vm: LessonPlansViewModel = viewModel(factory = AppViewModels.Factory),
) {
    val sessionUi by session.ui.collectAsStateWithLifecycle()
    val settings by session.settings.collectAsStateWithLifecycle()
    val school = sessionUi.school ?: return
    val me = session.me(data, settings, sessionUi)
    LaunchedEffect(school.id) { vm.bind(school.id, mine = true) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val openFile = rememberFileOpener(vm)

    if (me == null) {
        Message(
            "Which teacher are you?",
            "Your account's email isn't on a teacher here. Choose yourself in Settings → I am, then hand in your lesson plans.",
            "Open Settings", onOpenSettings,
        )
        return
    }
    val plans = ui.plans ?: run { Loading("Loading your lesson plans…"); return }

    // Which form is open: none, a new plan, or the plan being changed.
    var creating by rememberSaveable { mutableStateOf(false) }
    var editing by remember { mutableStateOf<LessonPlan?>(null) }
    var open by rememberSaveable { mutableStateOf<Int?>(null) }
    var confirming by rememberSaveable { mutableStateOf<Int?>(null) }

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Text("My lesson plans", style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(top = 8.dp))
            Text(me.name, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            ui.message?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 8.dp)) }
        }
        if (creating || editing != null) {
            item {
                PlanForm(
                    initial = editing, busy = ui.busy, onError = vm::fail,
                    onCancel = { creating = false; editing = null },
                ) { title, from, to, content, removed, adding ->
                    vm.save(editing, me.id, title, from, to, content, removed, adding) { creating = false; editing = null }
                }
            }
        } else {
            item { PrimaryButton("New lesson plan", { vm.clearMessage(); creating = true }, Modifier.fillMaxWidth()) }
        }
        if (plans.isEmpty() && !creating) {
            item { Message("Nothing handed in yet", "Your lesson plans show here, with whether they've been approved.") }
        }
        items(plans, key = { it.id }) { plan ->
            Card(onClick = { open = if (open == plan.id) null else plan.id }) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    PlanHeader(plan, showTeacher = false)
                    if (open != plan.id && plan.status == LessonPlanRules.CHANGES && !plan.reviewerComment.isNullOrBlank()) {
                        Text(plan.reviewerComment, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
                    }
                    if (open == plan.id) {
                        PlanDetails(plan) { f -> openFile(plan, f) }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            SecondaryButton("Edit", { vm.clearMessage(); creating = false; editing = plan })
                            if (confirming == plan.id) {
                                PrimaryButton("Yes, delete it", { vm.delete(plan); confirming = null; open = null })
                                SecondaryButton("Keep it", { confirming = null })
                            } else {
                                SecondaryButton("Delete", { confirming = plan.id })
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * For a school's admins: every teacher's lesson plans, the ones waiting for
 * review first. Read a plan and its documents, then approve it or send it
 * back with a comment.
 */
@Composable
fun ReviewPlansScreen(
    session: SessionViewModel,
    vm: LessonPlansViewModel = viewModel(factory = AppViewModels.Factory),
) {
    val sessionUi by session.ui.collectAsStateWithLifecycle()
    val school = sessionUi.school ?: return
    LaunchedEffect(school.id) { vm.bind(school.id, mine = false) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val openFile = rememberFileOpener(vm)

    if (!school.isAdmin) {
        Message("Admins only", "Only a school's admins can review lesson plans.")
        return
    }
    val plans = ui.plans ?: run { Loading("Loading lesson plans…"); return }

    var filter by rememberSaveable { mutableStateOf<String?>(LessonPlanRules.SUBMITTED) }
    var open by rememberSaveable { mutableStateOf<Int?>(null) }
    var comment by rememberSaveable { mutableStateOf("") }
    val shown = plans.filter { filter == null || it.status == filter }
    val filters = listOf(
        LessonPlanRules.SUBMITTED to "Waiting", LessonPlanRules.CHANGES to "Changes asked for",
        LessonPlanRules.APPROVED to "Approved", null to "All",
    )

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Text("Review lesson plans", style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(top = 8.dp))
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                filters.forEach { (status, label) ->
                    Pill("$label (${LessonPlanRules.count(plans, status)})", filter == status) { filter = status }
                }
            }
            ui.message?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 8.dp)) }
        }
        if (shown.isEmpty()) {
            item {
                Message(
                    if (plans.isEmpty()) "No lesson plans yet" else "Nothing here",
                    if (plans.isEmpty()) "When teachers hand in plans, they show here." else "Try another filter.",
                )
            }
        }
        items(shown, key = { it.id }) { plan ->
            Card(onClick = {
                open = if (open == plan.id) null else plan.id
                comment = plan.reviewerComment.orEmpty()
                vm.clearMessage()
            }) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    PlanHeader(plan, showTeacher = true)
                    if (open == plan.id) {
                        PlanDetails(plan) { f -> openFile(plan, f) }
                        OutlinedTextField(
                            value = comment, onValueChange = { comment = it }, label = { Text("Comment for the teacher") },
                            minLines = 2, modifier = Modifier.fillMaxWidth(),
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            PrimaryButton("Approve", { vm.review(plan, "approve", comment) { open = null } }, busy = ui.busy)
                            SecondaryButton("Ask for changes", { vm.review(plan, "request_changes", comment) { open = null } }, enabled = !ui.busy)
                        }
                    }
                }
            }
        }
    }
}

/** Downloads a document and opens it in the phone's own viewer. */
@Composable
private fun rememberFileOpener(vm: LessonPlansViewModel): (LessonPlan, LessonPlanFile) -> Unit {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    return { plan, file ->
        scope.launch {
            try {
                val bytes = vm.download(plan, file)
                LessonPlanFiles.open(context, file, bytes)?.let { vm.fail(it) }
            } catch (e: ApiException) {
                vm.fail(e.message)
            }
        }
    }
}

@Composable
private fun PlanHeader(plan: LessonPlan, showTeacher: Boolean) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f)) {
            Text(plan.title, style = MaterialTheme.typography.titleMedium)
            Text(
                listOfNotNull(
                    if (showTeacher) plan.teacherName else null,
                    LessonPlanRules.range(plan.dateFrom, plan.dateTo),
                    plan.files.size.takeIf { it > 0 }?.let { "$it document${if (it == 1) "" else "s"}" },
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        StatusChip(plan.status)
    }
}

@Composable
private fun StatusChip(status: String) {
    val (back, text) = when (status) {
        LessonPlanRules.APPROVED -> Color(0xFFD1FAE5) to Color(0xFF065F46)
        LessonPlanRules.CHANGES -> Color(0xFFFFE4E6) to Color(0xFF9F1239)
        else -> Color(0xFFFEF3C7) to Color(0xFF92400E)
    }
    Box(Modifier.background(back, RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 3.dp)) {
        Text(LessonPlanRules.statusLabel(status), style = MaterialTheme.typography.labelMedium, color = text)
    }
}

/** What a plan says: the written part, its documents (tap to open), and the reviewer's verdict. */
@Composable
private fun PlanDetails(plan: LessonPlan, onOpenFile: (LessonPlanFile) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            plan.content?.takeIf { it.isNotBlank() } ?: "No written plan, see the documents.",
            style = MaterialTheme.typography.bodyMedium,
            color = if (plan.content.isNullOrBlank()) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
        )
        plan.files.forEach { f ->
            Row(
                Modifier.fillMaxWidth()
                    .background(MaterialTheme.colorScheme.surfaceContainerHigh, RoundedCornerShape(8.dp))
                    .clickable { onOpenFile(f) }
                    .padding(12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(f.filename, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium, maxLines = 1)
                Text("${LessonPlanRules.size(f.sizeBytes)} · Open", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (plan.reviewedAt != null) {
            val approved = plan.status == LessonPlanRules.APPROVED
            Text(
                (if (approved) "Approved" else "Changes asked for") + (plan.reviewedByName?.let { " by $it" } ?: ""),
                style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold,
                color = if (approved) Color(0xFF065F46) else MaterialTheme.colorScheme.error,
            )
            plan.reviewerComment?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
        }
    }
}

/** The "new" and "edit" form: title, days, the written plan, and documents. */
@Composable
private fun PlanForm(
    initial: LessonPlan?,
    busy: Boolean,
    onError: (String?) -> Unit,
    onCancel: () -> Unit,
    onSubmit: (String, String, String, String, List<LessonPlanFile>, List<PickedFile>) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val today = Dates.today()
    var title by rememberSaveable(initial?.id) { mutableStateOf(initial?.title.orEmpty()) }
    var from by rememberSaveable(initial?.id) { mutableStateOf(initial?.dateFrom ?: today) }
    var to by rememberSaveable(initial?.id) { mutableStateOf(initial?.dateTo ?: today) }
    var content by rememberSaveable(initial?.id) { mutableStateOf(initial?.content.orEmpty()) }
    val kept = remember(initial?.id) { mutableStateListOf<LessonPlanFile>().apply { addAll(initial?.files.orEmpty()) } }
    val removed = remember(initial?.id) { mutableStateListOf<LessonPlanFile>() }
    val adding = remember(initial?.id) { mutableStateListOf<PickedFile>() }
    var problem by remember { mutableStateOf<String?>(null) }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        scope.launch {
            val problems = mutableListOf<String>()
            for (uri in uris) {
                val (file, why) = readPicked(context, uri, kept.size + adding.size)
                if (file != null) adding.add(file) else if (why != null) problems.add(why)
            }
            problem = problems.joinToString(" ").ifEmpty { null }
        }
    }

    val week = LessonPlanRules.weekOf(today)
    val nextWeek = LessonPlanRules.weekOf(Dates.add(today, 7))
    val tomorrow = Dates.add(today, 1)
    val choices = listOf(
        "Today" to (today to today), "Tomorrow" to (tomorrow to tomorrow),
        "This week" to week, "Next week" to nextWeek,
    )

    Card {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(if (initial == null) "New lesson plan" else "Change lesson plan", style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(
                value = title, onValueChange = { title = it }, label = { Text("Title") }, singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Text("Which days", style = MaterialTheme.typography.labelLarge)
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                choices.forEach { (label, range) ->
                    Pill(label, from == range.first && to == range.second) { from = range.first; to = range.second }
                }
            }
            Text(LessonPlanRules.range(from, to), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedTextField(
                value = content, onValueChange = { content = it }, label = { Text("Write your plan") },
                minLines = 6, modifier = Modifier.fillMaxWidth(),
            )
            Text("Or attach documents", style = MaterialTheme.typography.labelLarge)
            Text(
                "Word, Excel, PowerPoint, PDF, a picture or a text file. Up to ${LessonPlanRules.MAX_FILES} documents, ${LessonPlanRules.MAX_FILE_MB} MB each.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            kept.toList().forEach { f ->
                DocumentRow(f.filename, LessonPlanRules.size(f.sizeBytes)) { kept.remove(f); removed.add(f) }
            }
            adding.toList().forEach { f ->
                DocumentRow(f.name, "${LessonPlanRules.size(f.bytes.size.toLong())} · to upload") { adding.remove(f) }
            }
            SecondaryButton("Attach documents", { picker.launch(arrayOf("*/*")) })
            problem?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PrimaryButton(
                    if (initial == null) "Hand in for review" else "Save and hand in again",
                    {
                        val why = LessonPlanRules.problem(title, from, to, content, kept.size + adding.size)
                        problem = why
                        if (why == null) {
                            onError(null)
                            onSubmit(title, from, to, content, removed.toList(), adding.toList())
                        }
                    },
                    busy = busy,
                )
                SecondaryButton("Cancel", onCancel, enabled = !busy)
            }
        }
    }
}

@Composable
private fun DocumentRow(name: String, detail: String, onRemove: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerHigh, RoundedCornerShape(8.dp)).padding(start = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
            Text(name, style = MaterialTheme.typography.bodyMedium, maxLines = 1)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text("Remove", Modifier.clickable { onRemove() }.padding(12.dp), style = MaterialTheme.typography.labelLarge)
    }
}

/** Reads a document the person chose, or says why it can't be attached. */
private suspend fun readPicked(context: Context, uri: Uri, taken: Int): Pair<PickedFile?, String?> = withContext(Dispatchers.IO) {
    var name = "document"
    var size = -1L
    context.contentResolver.query(uri, null, null, null, null)?.use { cur ->
        if (cur.moveToFirst()) {
            val n = cur.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (n >= 0) name = cur.getString(n) ?: name
            val s = cur.getColumnIndex(OpenableColumns.SIZE)
            if (s >= 0 && !cur.isNull(s)) size = cur.getLong(s)
        }
    }
    // Check what is known before reading the file into memory.
    LessonPlanRules.fileProblem(name, if (size < 0) 1L else size, taken)?.let { return@withContext null to it }
    val bytes = context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
        ?: return@withContext null to "$name couldn't be read."
    LessonPlanRules.fileProblem(name, bytes.size.toLong(), taken)?.let { return@withContext null to it }
    PickedFile(name, context.contentResolver.getType(uri) ?: "application/octet-stream", bytes) to null
}
