package com.timetablz.app.data

import okhttp3.MultipartBody
import okhttp3.ResponseBody
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming

/** The Rivelle API (the website's backend), as Retrofit sees it. Base: https://rivelletimetables.com/api/ */
interface TimetablzApi {
    @POST("auth/login") suspend fun login(@Body body: LoginRequest): TokenResponse
    @POST("auth/google") suspend fun google(@Body body: GoogleRequest): TokenResponse
    @GET("auth/me") suspend fun me(): User
    @POST("auth/accept-terms") suspend fun acceptTerms(@Body body: TermsRequest): User

    @GET("schools") suspend fun schools(): List<School>
    @GET("periods") suspend fun periods(@Query("school_id") schoolId: Int): List<Period>
    @GET("class-groups") suspend fun classGroups(@Query("school_id") schoolId: Int): List<ClassGroup>
    @GET("teachers") suspend fun teachers(@Query("school_id") schoolId: Int): List<Teacher>
    @GET("timetables") suspend fun timetables(@Query("school_id") schoolId: Int): List<TimetableSummary>
    @GET("timetables/{id}") suspend fun timetable(@Path("id") id: Int): Timetable

    @GET("schools/{id}/substitutions") suspend fun covers(@Path("id") schoolId: Int): List<CoverLogDto>
    @POST("schools/{id}/substitutions") suspend fun saveCover(@Path("id") schoolId: Int, @Body body: SaveCoverRequest): CoverLogDto
    @GET("schools/{id}/substitutions/summary") suspend fun summary(
        @Path("id") schoolId: Int, @Query("date") date: String, @Query("category") category: String? = null,
    ): SummaryDto
    @GET("schools/{id}/grade-categories") suspend fun gradeParts(@Path("id") schoolId: Int): List<GradePartDto>
    @POST("schools/{id}/substitutions/notify") suspend fun notify(@Path("id") schoolId: Int, @Body body: NotifyRequest): NotifyDto

    // Lesson plans: a teacher gets their own, an admin everyone's (mine = only your own).
    @GET("schools/{id}/lesson-plans") suspend fun lessonPlans(@Path("id") schoolId: Int, @Query("mine") mine: Boolean = false): List<LessonPlan>
    @POST("schools/{id}/lesson-plans") suspend fun createLessonPlan(@Path("id") schoolId: Int, @Body body: LessonPlanRequest): LessonPlan
    @PATCH("schools/{id}/lesson-plans/{plan}") suspend fun updateLessonPlan(
        @Path("id") schoolId: Int, @Path("plan") planId: Int, @Body body: LessonPlanUpdateRequest,
    ): LessonPlan
    @DELETE("schools/{id}/lesson-plans/{plan}") suspend fun deleteLessonPlan(@Path("id") schoolId: Int, @Path("plan") planId: Int)
    @Multipart @POST("schools/{id}/lesson-plans/{plan}/files") suspend fun uploadLessonPlanFile(
        @Path("id") schoolId: Int, @Path("plan") planId: Int, @Part file: MultipartBody.Part,
    ): LessonPlanFile
    @DELETE("schools/{id}/lesson-plans/{plan}/files/{file}") suspend fun deleteLessonPlanFile(
        @Path("id") schoolId: Int, @Path("plan") planId: Int, @Path("file") fileId: Int,
    )
    @Streaming @GET("schools/{id}/lesson-plans/{plan}/files/{file}") suspend fun downloadLessonPlanFile(
        @Path("id") schoolId: Int, @Path("plan") planId: Int, @Path("file") fileId: Int,
    ): ResponseBody
    @POST("schools/{id}/lesson-plans/{plan}/review") suspend fun reviewLessonPlan(
        @Path("id") schoolId: Int, @Path("plan") planId: Int, @Body body: ReviewRequest,
    ): LessonPlan
}
