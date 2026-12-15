from django.contrib import admin
from .models import UserProfile, ClassGroup, Student, Attendance, Exam, MarkEntry, TeacherAttendance, Subject

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'centre')
    list_filter = ('role', 'centre', 'centres')
    filter_horizontal = ('centres',)

@admin.register(ClassGroup)
class ClassGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'teacher')

@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ('name', 'class_group')
    list_filter = ('class_group',)
    filter_horizontal = ('teachers',)

@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('student_id', 'first_name', 'last_name', 'class_group', 'is_active')
    list_filter = ('class_group', 'is_active')
    search_fields = ('student_id', 'first_name', 'last_name')

@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'date', 'status', 'marked_by')
    list_filter = ('date', 'status', 'student__class_group')

@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ('name', 'class_group', 'date', 'max_marks')
    list_filter = ('class_group', 'date')

@admin.register(MarkEntry)
class MarkEntryAdmin(admin.ModelAdmin):
    list_display = ('student', 'exam', 'marks_obtained', 'percentage')
    list_filter = ('exam__class_group', 'exam')

@admin.register(TeacherAttendance)
class TeacherAttendanceAdmin(admin.ModelAdmin):
    list_display = ('teacher', 'centre', 'date', 'time_in', 'time_out', 'status', 'approved_by')
    list_filter = ('status', 'centre', 'date')
    search_fields = ('teacher__username', 'teacher__first_name', 'other_subject', 'portion')
