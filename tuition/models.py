from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

class Centre(models.Model):
    """Represents a physical branch or location"""
    name = models.CharField(max_length=100, unique=True, help_text="e.g. Town Branch, City Branch")
    code = models.CharField(max_length=20, unique=True, help_text="e.g. TCNTR")
    address = models.TextField(blank=True)
    contact_number = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.code})"


class WorkingDay(models.Model):
    """Tracks which days are working days vs holidays globally or per centre"""
    date = models.DateField(unique=True)
    is_working_day = models.BooleanField(default=True)
    note = models.CharField(max_length=100, blank=True, help_text="e.g., Public Holiday, Sunday")

    class Meta:
        ordering = ['-date']

    def __str__(self):
        status = "Working Day" if self.is_working_day else "Holiday"
        return f"{self.date} - {status}"


class UserProfile(models.Model):
    ROLE_CHOICES = [
        ('admin', 'Admin'),
        ('teacher', 'Teacher'),
        ('parent', 'Parent'),
    ]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='parent')
    centre = models.ForeignKey(Centre, on_delete=models.SET_NULL, null=True, blank=True, related_name='staff_profiles')
    centres = models.ManyToManyField(Centre, blank=True, related_name='multi_centre_profiles')
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2, default=0.00, help_text="Hourly salary rate for teachers")

    def get_centres(self):
        """Return a queryset of all centres assigned to this profile."""
        if self.centre_id:
            return Centre.objects.filter(
                models.Q(id=self.centre_id) | models.Q(multi_centre_profiles=self)
            ).distinct().order_by('name')
        return self.centres.all().order_by('name')

    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"


class ClassGroup(models.Model):
    """Represents a Class or Batch"""
    name = models.CharField(max_length=100, help_text="e.g. Class 10 Science")
    description = models.TextField(blank=True)
    teacher = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, limit_choices_to={'profile__role': 'teacher'}, related_name='managed_classes')
    centre = models.ForeignKey(Centre, on_delete=models.CASCADE, null=True, blank=True, related_name='classes')

    class Meta:
        unique_together = [['name', 'centre']]

    def __str__(self):
        centre_name = f" ({self.centre.code})" if self.centre else ""
        return f"{self.name}{centre_name}"


class Student(models.Model):
    """Represents a Student"""
    student_id = models.CharField(max_length=50, unique=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='students')
    pin = models.CharField(max_length=4, help_text="4-digit PIN for Parent Login")
    parent_phone = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['class_group', 'first_name']

    def __str__(self):
        return f"{self.student_id} - {self.first_name} {self.last_name}"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"


class Attendance(models.Model):
    """Daily Attendance for a Student"""
    STATUS_CHOICES = [
        ('present', 'Present'),
        ('absent', 'Absent'),
        ('late', 'Late'),
    ]

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='attendances')
    date = models.DateField(default=timezone.now)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='present')
    marked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ['-date', 'student']
        unique_together = [['student', 'date']]

    def __str__(self):
        return f"{self.student} - {self.date} - {self.status}"


class Exam(models.Model):
    """Represents an Exam conducted for a ClassGroup"""
    name = models.CharField(max_length=100, help_text="e.g. Monthly Test 1")
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='exams')
    subject = models.ForeignKey('Subject', on_delete=models.SET_NULL, null=True, blank=True, related_name='exams')
    date = models.DateField(default=timezone.now)
    max_marks = models.DecimalField(max_digits=6, decimal_places=2, default=100)
    passing_marks = models.DecimalField(max_digits=6, decimal_places=2, default=40)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ['-date', 'name']

    def __str__(self):
        return f"{self.name} - {self.class_group.name} ({self.date})"


class Subject(models.Model):
    """Represents a Subject taught in a ClassGroup"""
    name = models.CharField(max_length=100, help_text="e.g. Physics, Chemistry")
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='subjects')
    teachers = models.ManyToManyField(
        User,
        blank=True,
        limit_choices_to={'profile__role': 'teacher'},
        related_name='assigned_subjects',
    )

    class Meta:
        ordering = ['name']
        unique_together = [['name', 'class_group']]

    def __str__(self):
        return f"{self.name} ({self.class_group.name})"


class MarkEntry(models.Model):
    """Marks obtained by a student in an Exam"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='marks')
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='marks')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='marks', null=True, blank=True)
    marks_obtained = models.DecimalField(max_digits=6, decimal_places=2)
    remarks = models.TextField(blank=True)
    entered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        unique_together = [['student', 'exam', 'subject']]
        ordering = ['-exam__date', '-marks_obtained']

    def __str__(self):
        subject_name = f" - {self.subject.name}" if self.subject else ""
        return f"{self.student.first_name} - {self.exam.name}{subject_name} - {self.marks_obtained}/{self.exam.max_marks}"

    @property
    def percentage(self):
        if self.exam.max_marks > 0:
            return (self.marks_obtained / self.exam.max_marks) * 100
        return 0


class HomeTask(models.Model):
    """Represents a Home Task or Homework assigned by a teacher/admin"""
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    class_group = models.ForeignKey(ClassGroup, on_delete=models.CASCADE, related_name='tasks')
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True, related_name='tasks')
    date = models.DateField(default=timezone.now)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']

    def __str__(self):
        subject_name = f" ({self.subject.name})" if self.subject else ""
        return f"{self.title}{subject_name} - {self.class_group.name} ({self.date})"


class HomeTaskCompletion(models.Model):
    """Tracks a parent marking a HomeTask as completed and teacher verification."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='task_completions')
    task = models.ForeignKey(HomeTask, on_delete=models.CASCADE, related_name='completions')
    completed_at = models.DateTimeField(auto_now_add=True)
    verified = models.BooleanField(default=False)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='verified_completions')
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [['student', 'task']]
        ordering = ['-completed_at']

    def __str__(self):
        return f"{self.student} - {self.task.title} - Completed at {self.completed_at}"


class StudentFee(models.Model):
    """Represents a fixed monthly fee assigned to a student for a specific month/year"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='assigned_fees')
    month = models.PositiveIntegerField(help_text="1 to 12")
    year = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [['student', 'month', 'year']]
        ordering = ['-year', '-month', 'student']

    def __str__(self):
        return f"{self.student} - {self.month}/{self.year} - {self.amount}"


class FeePayment(models.Model):
    """Represents a payment made by the parent/student for a specific month/year"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='payments')
    month = models.PositiveIntegerField(help_text="1 to 12")
    year = models.PositiveIntegerField()
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2)
    payment_date = models.DateField(default=timezone.now)
    payment_method = models.CharField(max_length=50, blank=True, help_text="e.g. Cash, Card, UPI, Online")
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-payment_date', '-created_at']

    def __str__(self):
        return f"{self.student} - Paid {self.amount_paid} for {self.month}/{self.year} on {self.payment_date}"


class TeacherAttendance(models.Model):
    """Self-marked teacher attendance with admin approval and duration tracking for salary calculation."""
    STATUS_CHOICES = [
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name='teacher_attendances')
    centre = models.ForeignKey(Centre, on_delete=models.SET_NULL, null=True, blank=True, related_name='teacher_attendances')
    date = models.DateField(default=timezone.now)
    time_in = models.TimeField()
    time_out = models.TimeField()
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True, related_name='teacher_attendances')
    other_subject = models.CharField(max_length=150, blank=True, help_text="Custom subject name if 'Other' is selected")
    portion = models.TextField(blank=True, help_text="Portion / topic covered during the session")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_teacher_attendances')
    approved_at = models.DateTimeField(null=True, blank=True)
    admin_remarks = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-time_in', '-created_at']

    @property
    def duration_minutes(self):
        from datetime import datetime, date as dt_date
        if not self.time_in or not self.time_out:
            return 0
        dt_in = datetime.combine(dt_date.today(), self.time_in)
        dt_out = datetime.combine(dt_date.today(), self.time_out)
        diff = (dt_out - dt_in).total_seconds()
        if diff <= 0:
            return 0
        return int(round(diff / 60))

    @property
    def duration_hours(self):
        from decimal import Decimal, ROUND_HALF_UP
        mins = self.duration_minutes
        if mins <= 0:
            return Decimal('0.00')
        return (Decimal(mins) / Decimal(60)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def duration_display(self):
        mins = self.duration_minutes
        hours, rem = divmod(mins, 60)
        if hours and rem:
            return f"{hours}h {rem}m"
        elif hours:
            return f"{hours}h"
        return f"{rem}m"

    @property
    def subject_display(self):
        if self.subject:
            return f"{self.subject.name} ({self.subject.class_group.name})"
        return self.other_subject or "—"

    def __str__(self):
        return f"{self.teacher.username} - {self.date} ({self.time_in}-{self.time_out}) [{self.status}]"

