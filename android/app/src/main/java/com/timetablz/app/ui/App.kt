package com.timetablz.app.ui

import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.FastOutLinearInEasing
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearOutSlowInEasing
import androidx.compose.animation.scaleIn
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.timetablz.app.ui.theme.TimetablzTheme

/** The whole app: sign in → terms → school → Menu / Substitution / Settings. */
@Composable
fun TimetablzApp(openTab: String? = null) {
    val session: SessionViewModel = viewModel(factory = AppViewModels.Factory)
    val ui by session.ui.collectAsStateWithLifecycle()
    val settings by session.settings.collectAsStateWithLifecycle()

    // The opening plays until it ends (or is tapped) and the app is ready, then fades into it.
    var introDone by rememberSaveable { mutableStateOf(false) }
    val showApp = introDone && !ui.starting

    TimetablzTheme(settings.theme) {
        Crossfade(targetState = showApp, animationSpec = tween(450), label = "intro") { ready ->
            if (!ready) {
                IntroScreen { introDone = true }
            } else {
                Surface(color = MaterialTheme.colorScheme.background) {
                    val user = ui.user
                    // Each stage of getting in fades into the next.
                    val stage = when {
                        user == null -> "login"
                        user.needsTerms -> "terms"
                        ui.school == null -> "schools"
                        else -> "home"
                    }
                    Crossfade(targetState = stage, animationSpec = tween(300), label = "stage") { s ->
                        when (s) {
                            "login" -> LoginScreen(session, ui)
                            "terms" -> TermsScreen(session, ui)
                            "schools" -> SchoolPicker(session, ui)
                            else -> Home(session, openTab)
                        }
                    }
                }
            }
        }
    }
}

/** Every page and its title. The first three are the bottom bar's. */
object Routes {
    const val MENU = "menu"
    const val SUBSTITUTION = "substitution"
    const val SETTINGS = "settings"
    const val MAKE_COVER = "menu/make-substitutions"
    const val MY_TIMETABLE = "menu/my-timetable"
    const val TEACHERS = "menu/teachers"
    const val CLASSES = "menu/classes"
    const val LESSON_PLANS = "menu/lesson-plans"
    const val REVIEW_PLANS = "menu/review-plans"

    val titles = mapOf(
        MAKE_COVER to "Make substitutions",
        MY_TIMETABLE to "My timetable",
        TEACHERS to "Teachers' timetables",
        CLASSES to "Class timetables",
        LESSON_PLANS to "Lesson plans",
        REVIEW_PLANS to "Review lesson plans",
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Home(session: SessionViewModel, openTab: String?) {
    val nav = rememberNavController()
    val ui by session.ui.collectAsStateWithLifecycle()
    val data by session.schoolData.collectAsStateWithLifecycle()
    val settings by session.settings.collectAsStateWithLifecycle()
    val school = ui.school ?: return
    val c = MaterialTheme.colorScheme
    val route = nav.currentBackStackEntryAsState().value?.destination?.route
    // Material's shared-axis distance.
    val shift = with(LocalDensity.current) { 56.dp.roundToPx() }
    val subPage = Routes.titles[route]

    Scaffold(
        containerColor = c.background,
        topBar = {
            Column {
                TopAppBar(
                    navigationIcon = {
                        if (subPage != null) {
                            IconButton(onClick = { nav.popBackStack() }) {
                                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                            }
                        }
                    },
                    title = { Text(subPage ?: school.name, style = MaterialTheme.typography.titleMedium, maxLines = 1) },
                    actions = {
                        IconButton(onClick = { session.refresh() }) { Icon(Icons.Default.Refresh, contentDescription = "Refresh") }
                    },
                    colors = TopAppBarDefaults.topAppBarColors(containerColor = c.background),
                )
                if (com.timetablz.app.BuildConfig.DEBUG) {
                    // So it's never mistaken for the real thing when judging smoothness.
                    Text(
                        "Debug build: slower than the real app. Use the release variant to judge speed.",
                        style = MaterialTheme.typography.labelSmall, color = c.error,
                        modifier = Modifier.padding(horizontal = 16.dp),
                    )
                }
                if (ui.refreshing) LinearProgressIndicator(Modifier.fillMaxWidth(), color = c.onSurface)
                if (ui.offline) {
                    Text(
                        "Offline: showing the last saved copy",
                        style = MaterialTheme.typography.labelMedium, color = c.onSurfaceVariant,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                    )
                }
            }
        },
        bottomBar = {
            NavigationBar(containerColor = c.background) {
                val colors = NavigationBarItemDefaults.colors(
                    selectedIconColor = c.onSurface, selectedTextColor = c.onSurface, indicatorColor = c.surfaceContainerHigh,
                    unselectedIconColor = c.onSurfaceVariant, unselectedTextColor = c.onSurfaceVariant,
                )
                val tab = when {
                    route == null || route.startsWith(Routes.MENU) -> Routes.MENU
                    else -> route
                }
                NavigationBarItem(
                    selected = tab == Routes.MENU, onClick = { nav.goTab(Routes.MENU) },
                    icon = { Icon(Icons.Default.Menu, contentDescription = null) }, label = { Text("Menu") }, colors = colors,
                )
                NavigationBarItem(
                    selected = tab == Routes.SUBSTITUTION, onClick = { nav.goTab(Routes.SUBSTITUTION) },
                    icon = { Icon(Icons.Default.Notifications, contentDescription = null) }, label = { Text("Substitution") }, colors = colors,
                )
                NavigationBarItem(
                    selected = tab == Routes.SETTINGS, onClick = { nav.goTab(Routes.SETTINGS) },
                    icon = { Icon(Icons.Default.Settings, contentDescription = null) }, label = { Text("Settings") }, colors = colors,
                )
            }
        },
    ) { padding ->
        Box(Modifier.padding(padding)) {
            // Motion that starts the instant you tap. Opening a page: it slides in
            // from the right over the old one, which drifts left and fades - both
            // moving from the first frame. Between tabs: a quick cross-fade, the
            // new tab growing a touch into place. Back reverses the slide.
            NavHost(
                nav,
                startDestination = if (openTab == "substitution") Routes.SUBSTITUTION else Routes.MENU,
                enterTransition = {
                    if (isTabSwitch(initialState.destination.route, targetState.destination.route)) tabIn()
                    else slideInHorizontally(axis) { shift } + fadeIn(tween(180, easing = LinearOutSlowInEasing))
                },
                exitTransition = {
                    if (isTabSwitch(initialState.destination.route, targetState.destination.route)) tabOut()
                    else slideOutHorizontally(axis) { -shift / 2 } + fadeOut(tween(200, easing = FastOutLinearInEasing))
                },
                popEnterTransition = {
                    if (isTabSwitch(initialState.destination.route, targetState.destination.route)) tabIn()
                    else slideInHorizontally(axis) { -shift / 2 } + fadeIn(tween(200, easing = LinearOutSlowInEasing))
                },
                popExitTransition = {
                    if (isTabSwitch(initialState.destination.route, targetState.destination.route)) tabOut()
                    else slideOutHorizontally(axis) { shift } + fadeOut(tween(180, easing = FastOutLinearInEasing))
                },
            ) {
                composable(Routes.MENU) {
                    Page { MenuScreen(school, ui.user, session.me(data, settings, ui)) { nav.navigate(it) } }
                }
                composable(Routes.SETTINGS) { Page { SettingsScreen(session) } }
                composable(Routes.SUBSTITUTION) {
                    Page { WithData(session, data) { d -> MySubstitutionsScreen(session, d) { nav.goTab(Routes.SETTINGS) } } }
                }
                composable(Routes.MAKE_COVER) { Page { WithData(session, data) { d -> CoverScreen(session, d) } } }
                composable(Routes.MY_TIMETABLE) {
                    Page {
                        WithData(session, data) { d ->
                            val me = session.me(d, settings, ui)
                            if (me == null) {
                                Message("Which teacher are you?", "Choose yourself in Settings → I am, and your timetable shows here.",
                                    "Open Settings") { nav.goTab(Routes.SETTINGS) }
                            } else {
                                TimetableScreen(d, mode = "mine", fixedTeacherId = me.id)
                            }
                        }
                    }
                }
                composable(Routes.TEACHERS) { Page { WithData(session, data) { d -> TimetableScreen(d, mode = "teacher") } } }
                composable(Routes.CLASSES) { Page { WithData(session, data) { d -> TimetableScreen(d, mode = "section") } } }
                composable(Routes.LESSON_PLANS) {
                    Page { WithData(session, data) { d -> LessonPlansScreen(session, d) { nav.goTab(Routes.SETTINGS) } } }
                }
                composable(Routes.REVIEW_PLANS) { Page { ReviewPlansScreen(session) } }
            }
        }
    }
}

/** The school's data, or a loading / couldn't-load message in its place. */
@Composable
private fun WithData(session: SessionViewModel, data: com.timetablz.app.data.SchoolData?, content: @Composable (com.timetablz.app.data.SchoolData) -> Unit) {
    val ui by session.ui.collectAsStateWithLifecycle()
    when {
        data != null -> content(data)
        ui.refreshing || ui.loading -> Loading()
        else -> Message("Couldn't load the school", ui.error ?: "Check your connection and try again.", "Try again") { session.refresh() }
    }
}

/** Bottom-bar navigation: one copy of each tab, each keeping its place. */
private fun NavHostController.goTab(route: String) = navigate(route) {
    popUpTo(graph.findStartDestination().id) { saveState = true }
    launchSingleTop = true
    restoreState = true
}

// ---------------------------------------------------------------- motion

private val Tabs = setOf(Routes.MENU, Routes.SUBSTITUTION, Routes.SETTINGS)

private fun isTabSwitch(from: String?, to: String?) = from in Tabs && to in Tabs

/** Page slide: 280 ms, standard easing. */
private val axis = tween<IntOffset>(280, easing = FastOutSlowInEasing)

private fun tabIn(): EnterTransition =
    fadeIn(tween(200, easing = LinearOutSlowInEasing)) +
        scaleIn(tween(240, easing = FastOutSlowInEasing), initialScale = 0.98f)

private fun tabOut(): ExitTransition = fadeOut(tween(120, easing = FastOutLinearInEasing))

/** Each page is opaque, so the one sliding in covers the one leaving cleanly. */
@Composable
private fun Page(content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) { content() }
}
