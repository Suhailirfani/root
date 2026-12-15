from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib import messages
from django.db.models import Sum, F, Window, Q
from django.db.models.functions import Rank
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.utils import timezone
from .models import Student, Attendance, Exam, MarkEntry, ClassGroup, UserProfile, Subject, Centre, HomeTask, WorkingDay, HomeTaskCompletion, TeacherAttendance
from django.contrib.auth.models import User
import csv
import random
import string
import json

from django.http import JsonResponse, HttpResponse
from django.template.loader import get_template
from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
try:
    from xhtml2pdf import pisa
except ImportError:
    pisa = None

def generate_pin(length=4):
    return ''.join(random.choices(string.digits, k=length))

from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie

@never_cache
def landing_page_view(request):
    return render(request, 'tuition/landing.html')

@never_cache
@ensure_csrf_cookie
def parent_login_view(request):
    if request.method == 'POST':
        student_id = request.POST.get('student_id')
        pin = request.POST.get('pin')
        
        try:
            student = Student.objects.get(student_id=student_id, pin=pin)
            # Store student ID in session
            request.session['logged_in_student'] = student.id
            return redirect('parent_dashboard')
        except Student.DoesNotExist:
            messages.error(request, 'Invalid Student ID or PIN.')
            
    return render(request, 'tuition/parent_login.html')

def parent_logout_view(request):
    if 'logged_in_student' in request.session:
        del request.session['logged_in_student']
    logout(request)
    return redirect('landing_page')

def get_student_dashboard_context(student):
    class_group = student.class_group
    
    # 1. Attendance calculation
    # Total days should be based on the number of attendance records for the student
    total_days = Attendance.objects.filter(student=student).count()
    
    # Present and late both count towards positive attendance (or you can adjust this if late is half)
    present_days = Attendance.objects.filter(student=student, status__in=['present', 'late']).count()
    attendance_percentage = (present_days / total_days * 100) if total_days > 0 else 0
    
    # Today's attendance status
    today = timezone.now().date()
    today_attendance = Attendance.objects.filter(student=student, date=today).first()
    today_status = today_attendance.status if today_attendance else None
    
    # 2. Performance chart data (for this student)
    marks = MarkEntry.objects.filter(student=student).order_by('exam__date')
    labels = [f"{mark.exam.name} ({mark.subject.name})" if mark.subject else mark.exam.name for mark in marks]
    data = [float(mark.percentage) for mark in marks]
    
    # 3. Leaderboard Calculation
    # We want to rank students in the same class group based on total marks obtained across all exams
    students_in_class = Student.objects.filter(class_group=class_group)
    
    leaderboard_data = []
    for s in students_in_class:
        total_marks = MarkEntry.objects.filter(student=s).aggregate(total=Sum('marks_obtained'))['total'] or 0
        total_max = MarkEntry.objects.filter(student=s).aggregate(max_total=Sum('exam__max_marks'))['max_total'] or 0
        
        leaderboard_data.append({
            'student_name': s.full_name,
            'is_current': s.id == student.id,
            'total_marks': float(total_marks),
            'total_max': float(total_max)
        })
        
    # Sort leaderboard by total_marks descending
    leaderboard_data.sort(key=lambda x: x['total_marks'], reverse=True)
    
    # Add ranks
    rank = 1
    for i, entry in enumerate(leaderboard_data):
        if i > 0 and entry['total_marks'] < leaderboard_data[i-1]['total_marks']:
            rank = i + 1
        entry['rank'] = rank

    # 4. Upcoming Exams
    today = timezone.now().date()
    upcoming_exams = Exam.objects.filter(class_group=class_group, date__gte=today).order_by('date')[:5]
    today_tasks = HomeTask.objects.filter(class_group=class_group, date=today).order_by('-created_at')
    # Attach each task's completion for current student
    for task in today_tasks:
        task.completion = HomeTaskCompletion.objects.filter(task=task, student=student).first()

    # 5. Matrix Marks Grid (Detailed Mark List)
    subjects = class_group.subjects.all().order_by('name')
    
    exam_groups = {}
    for mark in marks:
        exam_id = mark.exam.id
        if exam_id not in exam_groups:
            exam_groups[exam_id] = {
                'exam': mark.exam,
                'subject_marks': {},
                'total_obtained': 0,
                'total_max': 0,
                'failed_any': False,
                'has_marks': False
            }
        
        subj_id = mark.subject.id if mark.subject else None
        is_pass = mark.marks_obtained >= mark.exam.passing_marks
        
        exam_groups[exam_id]['subject_marks'][subj_id] = {
            'obtained': mark.marks_obtained,
            'is_pass': is_pass
        }
        
        exam_groups[exam_id]['total_obtained'] += mark.marks_obtained
        exam_groups[exam_id]['total_max'] += mark.exam.max_marks
        if not is_pass:
            exam_groups[exam_id]['failed_any'] = True
        exam_groups[exam_id]['has_marks'] = True

    for eg in exam_groups.values():
        total_obtained = eg['total_obtained']
        total_max = eg['total_max']
        eg['percentage'] = (total_obtained / total_max * 100) if total_max > 0 else 0
        eg['is_pass'] = not eg['failed_any'] and eg['has_marks']
        
        # Pre-format ordered marks list for the template matrix
        row_marks = []
        if subjects.exists():
            for subject in subjects:
                m_info = eg['subject_marks'].get(subject.id)
                row_marks.append({
                    'subject_name': subject.name,
                    'obtained': m_info['obtained'] if m_info else None,
                    'is_pass': m_info['is_pass'] if m_info else False,
                    'has_mark': m_info is not None
                })
        else:
            m_info = eg['subject_marks'].get(None)
            row_marks.append({
                'subject_name': 'General',
                'obtained': m_info['obtained'] if m_info else None,
                'is_pass': m_info['is_pass'] if m_info else False,
                'has_mark': m_info is not None
            })
        eg['row_marks'] = row_marks

    detailed_mark_list = list(exam_groups.values())
    detailed_mark_list.sort(key=lambda x: x['exam'].date, reverse=True)

    # 6. JSON-serializable data for Chart.js (Chronological order)
    chart_list = list(exam_groups.values())
    chart_list.sort(key=lambda x: x['exam'].date)
    
    serializable_marks = []
    for item in chart_list:
        subj_marks = {}
        for sm_id, sm_info in item['subject_marks'].items():
            subj_marks[str(sm_id) if sm_id is not None else "None"] = float(sm_info['obtained'])
            
        serializable_marks.append({
            'exam_name': item['exam'].name,
            'exam_date': item['exam'].date.strftime('%Y-%m-%d'),
            'total_obtained': float(item['total_obtained']),
            'total_max': float(item['total_max']),
            'percentage': float(item['percentage']),
            'subject_marks': subj_marks
        })
        
    chart_subjects = [{'id': s.id, 'name': s.name} for s in subjects]

    # 7. Calendar Data
    attendance_records = Attendance.objects.filter(student=student)
    attendance_dict = {att.date.strftime('%Y-%m-%d'): att.status for att in attendance_records}
    
    working_days = WorkingDay.objects.all()
    working_days_dict = {wd.date.strftime('%Y-%m-%d'): wd.is_working_day for wd in working_days}

    # 8. Fees Overview
    total_fixed_fee = StudentFee.objects.filter(student=student).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    total_fee_paid = FeePayment.objects.filter(student=student).aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
    fee_balance_due = total_fixed_fee - total_fee_paid

    return {
        'student': student,
        'attendance_percentage': attendance_percentage,
        'today_status': today_status,
        'attendance_json': json.dumps(attendance_dict),
        'working_days_json': json.dumps(working_days_dict),
        'chart_labels': labels,
        'chart_data': data,
        'subjects': subjects,
        'detailed_mark_list': detailed_mark_list,
        'chart_marks_json': serializable_marks,
        'chart_subjects_json': chart_subjects,
        'leaderboard': leaderboard_data,
        'upcoming_exams': upcoming_exams,
        'today_tasks': today_tasks,
        'fee_balance_due': fee_balance_due,
    }


def parent_dashboard_view(request):
    student_id = request.session.get('logged_in_student')
    if not student_id:
        return redirect('parent_login')
        
    student = get_object_or_404(Student, id=student_id)
    context = get_student_dashboard_context(student)
    return render(request, 'tuition/parent_dashboard.html', context)

def download_progress_card_pdf_view(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    
    # Permission checks similar to dashboard
    profile = getattr(request.user, 'profile', None)
    if profile and profile.role in ['teacher', 'admin']:
        assigned_centres = profile.get_centres()
        if assigned_centres.exists() and not assigned_centres.filter(id=student.class_group.centre_id).exists():
            messages.error(request, "Access denied.")
            return redirect('landing_page')
    elif not (request.user.is_superuser or request.user.is_staff):
        logged_in_id = request.session.get('logged_in_student')
        if not logged_in_id or int(logged_in_id) != student.id:
            messages.error(request, "Access denied.")
            return redirect('parent_login')
            
    context = get_student_dashboard_context(student)
    template = get_template('tuition/progress_card_pdf.html')
    html = template.render(context)
    
    result = BytesIO()
    if pisa:
        pdf = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), result)
        if not pdf.err:
            response = HttpResponse(result.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{student.full_name}_Progress_Card.pdf"'
            return response
    
    messages.error(request, "Failed to generate PDF on the server.")
    return redirect(request.META.get('HTTP_REFERER', 'landing_page'))

@login_required(login_url='teacher_login')
def teacher_student_dashboard_view(request, student_id):
    profile = getattr(request.user, 'profile', None)
    if not (request.user.is_superuser or request.user.is_staff or (profile and profile.role in ['teacher', 'admin'])):
        messages.error(request, "Access denied.")
        return redirect('landing_page')
        
    student = get_object_or_404(Student, id=student_id)
    
    # Ensure a teacher can only view their own centres' students if restricted
    if profile and profile.role == 'teacher':
        assigned_centres = profile.get_centres()
        if assigned_centres.exists() and not assigned_centres.filter(id=student.class_group.centre_id).exists():
            messages.error(request, "Access denied. Student not in your centre.")
            return redirect('teacher_dashboard')
            
    context = get_student_dashboard_context(student)
    context['is_teacher_viewing'] = True  # Add a flag to context if needed
    return render(request, 'tuition/parent_dashboard.html', context)

# --- Homework Completion Views ---

from django.contrib import messages
from django.utils import timezone

def parent_complete_task(request, task_id):
    """Allow a parent to mark a HomeTask as completed for their child."""
    student_id = request.session.get('logged_in_student')
    if not student_id:
        return redirect('parent_login')
    student = get_object_or_404(Student, id=student_id)
    task = get_object_or_404(HomeTask, id=task_id, class_group=student.class_group)
    # Create completion if not exists
    completion, created = HomeTaskCompletion.objects.get_or_create(student=student, task=task)
    if created:
        messages.success(request, "Home task marked as completed.")
    else:
        messages.info(request, "Home task was already marked as completed.")
    return redirect('parent_dashboard')

def parent_delete_completion(request, completion_id):
    """Allow a parent to delete their completion (editability)."""
    student_id = request.session.get('logged_in_student')
    if not student_id:
        return redirect('parent_login')
    student = get_object_or_404(Student, id=student_id)
    completion = get_object_or_404(HomeTaskCompletion, id=completion_id, student=student)
    completion.delete()
    messages.success(request, "Home task completion removed. You can re-mark it if needed.")
    return redirect('parent_dashboard')

@login_required(login_url='teacher_login')
def teacher_verify_completion(request, completion_id):
    """Allow a teacher or admin to verify a student's task completion."""
    profile = getattr(request.user, 'profile', None)
    role = getattr(profile, 'role', None)
    if role not in ['teacher', 'admin'] and not request.user.is_superuser:
        messages.error(request, "Only teachers can verify completions.")
        return redirect('teacher_dashboard')
    completion = get_object_or_404(HomeTaskCompletion, id=completion_id)
    completion.verified = True
    completion.verified_by = request.user
    completion.verified_at = timezone.now()
    completion.save()
    messages.success(request, "Completion verified.")
    # Redirect back to the task management page for the class
    class_id = completion.task.class_group.id
    return redirect('manage_tasks', class_id=class_id)



# --- Teacher / Admin Views ---

@never_cache
@ensure_csrf_cookie
def teacher_login_view(request):
    if request.method == 'POST':
        u = request.POST.get('username')
        p = request.POST.get('password')
        user = authenticate(request, username=u, password=p)
        if user is not None:
            if hasattr(user, 'profile') and user.profile.role == 'teacher':
                login(request, user)
                return redirect('teacher_dashboard')
            else:
                messages.error(request, 'Access Denied. Teacher account required.')
        else:
            messages.error(request, 'Invalid Username or Password.')
    return render(request, 'tuition/teacher_login.html')


def teacher_logout_view(request):
    logout(request)
    return redirect('landing_page')

@never_cache
@ensure_csrf_cookie
def admin_login_view(request):
    if request.method == 'POST':
        u = request.POST.get('username')
        p = request.POST.get('password')
        user = authenticate(request, username=u, password=p)
        if user is not None:
            if user.is_superuser or (hasattr(user, 'profile') and user.profile.role == 'admin'):
                login(request, user)
                return redirect('admin_dashboard')
            else:
                messages.error(request, 'Access Denied. Admin account required.')
        else:
            messages.error(request, 'Invalid Username or Password.')
    return render(request, 'tuition/admin_login.html')


def admin_logout_view(request):
    logout(request)
    return redirect('landing_page')

def get_teacher_class_or_404(request, class_id):
    profile = getattr(request.user, 'profile', None)
    if profile and profile.role == 'teacher':
        assigned_centres = profile.get_centres()
        if assigned_centres.exists():
            return get_object_or_404(ClassGroup, id=class_id, centre__in=assigned_centres)
    return get_object_or_404(ClassGroup, id=class_id)

@login_required(login_url='teacher_login')
def teacher_dashboard_view(request):
    classes = ClassGroup.objects.all().select_related('centre', 'teacher')
    profile = getattr(request.user, 'profile', None)
    
    if profile and profile.role == 'teacher':
        # Enforce that the teacher sees all classes in their designated centres
        assigned_centres = profile.get_centres()
        if assigned_centres.exists():
            classes = ClassGroup.objects.filter(centre__in=assigned_centres).select_related('centre', 'teacher')
        else:
            classes = ClassGroup.objects.filter(teacher=request.user).select_related('centre', 'teacher')
            
    return render(request, 'tuition/teacher_dashboard.html', {'classes': classes})

@login_required(login_url='teacher_login')
def mark_attendance_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    students = class_group.students.all()
    
    if request.method == 'POST':
        date = request.POST.get('date')
        for student in students:
            status = request.POST.get(f'status_{student.id}')
            if status:
                Attendance.objects.update_or_create(
                    student=student,
                    date=date,
                    defaults={'status': status, 'marked_by': request.user}
                )
        messages.success(request, f'Attendance marked for {date}.')
        return redirect('teacher_dashboard')
        
    return render(request, 'tuition/mark_attendance.html', {'class_group': class_group, 'students': students})

@login_required(login_url='teacher_login')
def monthly_attendance_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    students = class_group.students.all()
    
    import calendar
    from datetime import date
    
    # Get requested month and year, default to current
    month = int(request.GET.get('month', timezone.now().month))
    year = int(request.GET.get('year', timezone.now().year))
    
    # Get all configured days for this month (both working and non-working)
    working_days = WorkingDay.objects.filter(
        date__year=year, 
        date__month=month
    ).order_by('date')
    
    # Fetch existing attendance
    attendances = Attendance.objects.filter(
        student__in=students, 
        date__year=year, 
        date__month=month
    )
    
    # Organize attendance by student and date for easy lookup in template
    attendance_map = {}
    for att in attendances:
        if att.student_id not in attendance_map:
            attendance_map[att.student_id] = {}
        attendance_map[att.student_id][att.date] = att.status
        
    if request.method == 'POST':
        for student in students:
            for wd in working_days:
                if not wd.is_working_day or wd.date > timezone.now().date():
                    continue
                att_key = f"att_{student.id}_{wd.date.strftime('%Y-%m-%d')}"
                status_val = request.POST.get(att_key)
                if status_val in ['present', 'absent', 'late']:
                    Attendance.objects.update_or_create(
                        student=student,
                        date=wd.date,
                        defaults={'status': status_val, 'marked_by': request.user}
                    )
                elif status_val == 'unmarked':
                    Attendance.objects.filter(student=student, date=wd.date).delete()
        messages.success(request, f'Monthly attendance updated successfully for {calendar.month_name[month]} {year}.')
        return redirect('monthly_attendance', class_id=class_id)
        
    # Generate list of months for dropdown
    months = [{'value': i, 'name': calendar.month_name[i]} for i in range(1, 13)]
    
    context = {
        'class_group': class_group,
        'students': students,
        'working_days': working_days,
        'attendance_map': attendance_map,
        'current_month': month,
        'current_year': year,
        'months': months,
        'today': timezone.now().date()
    }
    return render(request, 'tuition/monthly_attendance.html', context)

@login_required(login_url='teacher_login')
def enter_marks_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    exams = class_group.exams.all()
    subjects = class_group.subjects.all()
    students = class_group.students.all()
    
    if request.method == 'POST':
        exam_id = request.POST.get('exam_id')
        subject_id = request.POST.get('subject_id')
        exam = get_object_or_404(Exam, id=exam_id)
        
        subject = None
        if not subject_id and exam.subject:
            subject = exam.subject
        elif subject_id:
            subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
            
        for student in students:
            # Handle duplicate inputs from mobile/desktop views by checking all submitted values
            marks_list = request.POST.getlist(f'marks_{student.id}')
            # Find the first non-empty mark, if any
            marks = next((m for m in marks_list if m.strip()), "")
            
            if marks:
                MarkEntry.objects.update_or_create(
                    student=student,
                    exam=exam,
                    subject=subject,
                    defaults={'marks_obtained': marks, 'entered_by': request.user}
                )
            else:
                # If marks is empty, delete any existing MarkEntry
                MarkEntry.objects.filter(student=student, exam=exam, subject=subject).delete()
        
        subject_name = f" ({subject.name})" if subject else ""
        messages.success(request, f'Marks entered for {exam.name}{subject_name}.')
        return redirect('teacher_dashboard')
        
    exam_id = request.GET.get('exam_id')
    subject_id = request.GET.get('subject_id')
    
    selected_exam = None
    selected_subject = None
    
    if exam_id:
        selected_exam = get_object_or_404(Exam, id=exam_id, class_group=class_group)
        if selected_exam.subject:
            selected_subject = selected_exam.subject
        elif subject_id:
            selected_subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
    elif subject_id:
        selected_subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
        
    show_marks = False
    if selected_exam:
        if not subjects.exists():
            show_marks = True
        elif selected_subject:
            show_marks = True
            
    if show_marks:
        marks = MarkEntry.objects.filter(exam=selected_exam, subject=selected_subject)
        marks_dict = {mark.student_id: mark.marks_obtained for mark in marks}
        for student in students:
            student.existing_mark = marks_dict.get(student.id, '')
            
    context = {
        'class_group': class_group,
        'exams': exams,
        'subjects': subjects,
        'students': students,
        'selected_exam': selected_exam,
        'selected_subject': selected_subject,
        'show_marks': show_marks
    }
    return render(request, 'tuition/enter_marks.html', context)

@login_required(login_url='teacher_login')
def view_marks_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    exams = class_group.exams.all()
    subjects = class_group.subjects.all()
    
    selected_exam = None
    selected_subject = None
    mark_entries = []
    
    exam_id = request.GET.get('exam_id')
    subject_id = request.GET.get('subject_id')
    
    if exam_id:
        selected_exam = get_object_or_404(Exam, id=exam_id, class_group=class_group)
        if selected_exam.subject:
            selected_subject = selected_exam.subject
        elif subject_id:
            selected_subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
    elif subject_id:
        selected_subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
        
    show_marks = False
    if selected_exam:
        if not subjects.exists():
            show_marks = True
        elif selected_subject:
            show_marks = True
            
    if show_marks:
        mark_entries = MarkEntry.objects.filter(exam=selected_exam, subject=selected_subject).order_by('-marks_obtained')
        
        # Calculate rank
        rank = 1
        for i, entry in enumerate(mark_entries):
            if i > 0 and entry.marks_obtained < mark_entries[i-1].marks_obtained:
                rank = i + 1
            entry.rank = rank

    context = {
        'class_group': class_group,
        'exams': exams,
        'subjects': subjects,
        'selected_exam': selected_exam,
        'selected_subject': selected_subject,
        'mark_entries': mark_entries,
        'show_marks': show_marks
    }
    return render(request, 'tuition/view_marks.html', context)


@login_required(login_url='teacher_login')
def manage_tasks_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    subjects = class_group.subjects.all()
    tasks = class_group.tasks.all().order_by('-date', '-created_at')
    
    for task in tasks:
        task.all_completions = task.completions.all().select_related('student', 'verified_by')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        subject_id = request.POST.get('subject_id')
        date = request.POST.get('date')
        
        if title and date:
            try:
                subject = None
                if subject_id:
                    subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
                
                HomeTask.objects.create(
                    title=title,
                    description=description,
                    class_group=class_group,
                    subject=subject,
                    date=date,
                    created_by=request.user
                )
                messages.success(request, 'Home Task created successfully.')
            except Exception as e:
                messages.error(request, f'Failed to create home task: {e}')
        else:
            messages.error(request, 'Title and Date are required fields.')
            
        return redirect('manage_tasks', class_id=class_id)
        
    return render(request, 'tuition/manage_tasks.html', {
        'class_group': class_group,
        'subjects': subjects,
        'tasks': tasks
    })


@login_required(login_url='teacher_login')
def delete_task_view(request, task_id):
    task = get_object_or_404(HomeTask, id=task_id)
    class_id = task.class_group.id
    
    profile = getattr(request.user, 'profile', None)
    if profile and profile.role == 'teacher':
        assigned_centres = profile.get_centres()
        if assigned_centres.exists() and not assigned_centres.filter(id=task.class_group.centre_id).exists():
            messages.error(request, 'You do not have permission to delete this task.')
            return redirect('teacher_dashboard')
            
    if request.method == 'POST':
        task.delete()
        messages.success(request, 'Home Task deleted successfully.')
        
    return redirect('manage_tasks', class_id=class_id)


@login_required(login_url='teacher_login')
def teacher_class_students_view(request, class_id):
    class_group = get_teacher_class_or_404(request, class_id)
        
    students = class_group.students.filter(is_active=True).order_by('first_name')
    return render(request, 'tuition/teacher_class_students.html', {
        'class_group': class_group,
        'students': students
    })

# --- Admin Portal Views ---

def is_admin(user):
    return user.is_superuser or user.is_staff or (hasattr(user, 'profile') and user.profile.role == 'admin')

def is_branch_restricted_admin(request):
    if request.user.is_authenticated and not request.user.is_superuser:
        profile = getattr(request.user, 'profile', None)
        if profile and profile.role == 'admin' and profile.centre:
            return True
    return False

def filter_teachers_by_centre(qs, centre):
    return qs.filter(Q(profile__centres=centre) | Q(profile__centre=centre)).distinct()

def get_admin_centre(request):
    if request.user.is_authenticated and not request.user.is_superuser:
        profile = getattr(request.user, 'profile', None)
        if profile and profile.role == 'admin' and profile.centre:
            return profile.centre
            
    centre_id = request.session.get('active_centre_id')
    if centre_id:
        try:
            return Centre.objects.get(id=centre_id)
        except Centre.DoesNotExist:
            request.session['active_centre_id'] = None
    return None

@login_required(login_url='teacher_login')
@user_passes_test(is_admin, login_url='/teacher/')
def admin_dashboard_view(request):
    active_centre = get_admin_centre(request)
    
    student_qs = Student.objects.filter(is_active=True)
    teacher_qs = User.objects.filter(profile__role='teacher')
    
    today = timezone.now().date()
    attendance_qs = Attendance.objects.filter(date=today)
    pending_teacher_att_qs = TeacherAttendance.objects.filter(status='pending')
    
    if active_centre:
        student_qs = student_qs.filter(class_group__centre=active_centre)
        teacher_qs = filter_teachers_by_centre(teacher_qs, active_centre)
        attendance_qs = attendance_qs.filter(student__class_group__centre=active_centre)
        pending_teacher_att_qs = pending_teacher_att_qs.filter(centre=active_centre)
        
    total_students = student_qs.count()
    total_teachers = teacher_qs.count()
    total_present = attendance_qs.filter(status='present').count()
    total_absent = attendance_qs.filter(status='absent').count()
    pending_teacher_attendance_count = pending_teacher_att_qs.count()
    
    context = {
        'total_students': total_students,
        'total_teachers': total_teachers,
        'total_present': total_present,
        'total_absent': total_absent,
        'pending_teacher_attendance_count': pending_teacher_attendance_count,
    }
    return render(request, 'tuition/admin_dashboard.html', context)

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_classes_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        name = request.POST.get('name')
        centre_id = request.POST.get('centre_id')
        teacher_id = request.POST.get('teacher_id')
        
        if active_centre:
            target_centre = active_centre
        elif centre_id:
            target_centre = get_object_or_404(Centre, id=centre_id)
        else:
            target_centre = Centre.objects.first()
            
        if name:
            if not target_centre:
                messages.error(request, 'Please create a centre first.')
            elif ClassGroup.objects.filter(name=name, centre=target_centre).exists():
                messages.error(request, 'A class with this name already exists in this centre.')
            else:
                teacher = None
                if teacher_id:
                    teacher = get_object_or_404(User, id=teacher_id, profile__role='teacher')
                ClassGroup.objects.create(name=name, centre=target_centre, teacher=teacher)
                messages.success(request, f'Class created successfully for {target_centre.name}.')
        return redirect('admin_classes')
        
    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre).select_related('centre', 'teacher')
        teachers = filter_teachers_by_centre(
            User.objects.filter(profile__role='teacher'), active_centre
        ).select_related('profile', 'profile__centre').prefetch_related('profile__centres')
    else:
        classes = ClassGroup.objects.all().select_related('centre', 'teacher')
        teachers = User.objects.filter(profile__role='teacher').select_related('profile', 'profile__centre').prefetch_related('profile__centres')
    return render(request, 'tuition/admin_classes.html', {
        'classes': classes,
        'teachers': teachers,
        'active_centre': active_centre,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_class_view(request, class_id):
    class_group = get_object_or_404(ClassGroup, id=class_id)
    active_centre = get_admin_centre(request)
    
    if active_centre and class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to edit this class.')
        return redirect('admin_classes')
        
    if request.method == 'POST':
        name = request.POST.get('name')
        centre_id = request.POST.get('centre_id')
        teacher_id = request.POST.get('teacher_id')
        description = request.POST.get('description', '')
        
        if name:
            if active_centre:
                target_centre = active_centre
            elif centre_id:
                target_centre = get_object_or_404(Centre, id=centre_id)
            else:
                target_centre = class_group.centre
                
            if ClassGroup.objects.filter(name=name, centre=target_centre).exclude(id=class_id).exists():
                messages.error(request, 'A class with this name already exists in this centre.')
            else:
                try:
                    class_group.name = name
                    class_group.centre = target_centre
                    class_group.description = description
                    if teacher_id:
                        class_group.teacher = get_object_or_404(User, id=teacher_id, profile__role='teacher')
                    else:
                        class_group.teacher = None
                    class_group.save()
                    messages.success(request, 'Class updated successfully.')
                    return redirect('admin_classes')
                except Exception as e:
                    messages.error(request, f'Failed to update class: {e}')
        else:
            messages.error(request, 'Class Name is required.')
            
    if active_centre:
        all_centres = [active_centre]
        teachers = filter_teachers_by_centre(User.objects.filter(profile__role='teacher'), active_centre)
    else:
        all_centres = Centre.objects.all()
        teachers = User.objects.filter(profile__role='teacher')
        
    return render(request, 'tuition/admin_edit_class.html', {
        'class_group': class_group,
        'all_centres': all_centres,
        'teachers': teachers,
        'active_centre': active_centre
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_class_view(request, class_id):
    class_group = get_object_or_404(ClassGroup, id=class_id)
    active_centre = get_admin_centre(request)
    
    if active_centre and class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to delete this class.')
        return redirect('admin_classes')
        
    if request.method == 'POST':
        class_group.delete()
        messages.success(request, 'Class deleted successfully.')
    return redirect('admin_classes')

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_all_subjects_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        class_id = request.POST.get('class_id', '').strip()
        teacher_ids = request.POST.getlist('teacher_ids') or ([request.POST.get('teacher_id')] if request.POST.get('teacher_id') else [])

        if name and class_id:
            class_group = get_object_or_404(ClassGroup, id=class_id)
            if active_centre and class_group.centre != active_centre:
                messages.error(request, 'You do not have permission to add a subject to this class.')
                return redirect('admin_all_subjects')
            if Subject.objects.filter(name=name, class_group=class_group).exists():
                messages.error(request, f'Subject "{name}" already exists in {class_group.name}.')
            else:
                subject = Subject.objects.create(name=name, class_group=class_group)
                if teacher_ids:
                    assigned_teachers = User.objects.filter(id__in=teacher_ids, profile__role='teacher')
                    subject.teachers.set(assigned_teachers)
                messages.success(request, 'Subject added successfully.')
        else:
            messages.error(request, 'Subject Name and Class are required.')
        return redirect('admin_all_subjects')

    filter_class_id = request.GET.get('class_id', '').strip()
    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre).select_related('centre').order_by('name')
        subjects = Subject.objects.filter(class_group__centre=active_centre).select_related('class_group', 'class_group__centre').prefetch_related('teachers').order_by('class_group__name', 'name')
        teachers = filter_teachers_by_centre(
            User.objects.filter(profile__role='teacher'), active_centre
        ).select_related('profile', 'profile__centre').prefetch_related('profile__centres').order_by('first_name', 'username')
    else:
        classes = ClassGroup.objects.all().select_related('centre').order_by('name')
        subjects = Subject.objects.all().select_related('class_group', 'class_group__centre').prefetch_related('teachers').order_by('class_group__name', 'name')
        teachers = User.objects.filter(profile__role='teacher').select_related('profile', 'profile__centre').prefetch_related('profile__centres').order_by('first_name', 'username')

    if filter_class_id:
        subjects = subjects.filter(class_group_id=filter_class_id)

    return render(request, 'tuition/admin_all_subjects.html', {
        'subjects': subjects,
        'classes': classes,
        'teachers': teachers,
        'active_centre': active_centre,
        'filter_class_id': filter_class_id,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_subjects_view(request, class_id):
    class_group = get_object_or_404(ClassGroup, id=class_id)
    active_centre = get_admin_centre(request)
    if active_centre and class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to manage subjects for this class.')
        return redirect('admin_classes')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        teacher_ids = request.POST.getlist('teacher_ids') or ([request.POST.get('teacher_id')] if request.POST.get('teacher_id') else [])
        if name:
            try:
                subject = Subject.objects.create(name=name, class_group=class_group)
                if teacher_ids:
                    assigned_teachers = User.objects.filter(id__in=teacher_ids, profile__role='teacher')
                    subject.teachers.set(assigned_teachers)
                messages.success(request, 'Subject added successfully.')
            except Exception as e:
                messages.error(request, f'Failed to add subject: {e}')
        else:
            messages.error(request, 'Please fill in all fields.')
        return redirect('admin_subjects', class_id=class_id)
        
    subjects = class_group.subjects.all().prefetch_related('teachers')
    if class_group.centre:
        teachers = filter_teachers_by_centre(
            User.objects.filter(profile__role='teacher'), class_group.centre
        ).order_by('first_name', 'username')
    else:
        teachers = User.objects.filter(profile__role='teacher').order_by('first_name', 'username')
    return render(request, 'tuition/admin_subjects.html', {
        'class_group': class_group,
        'subjects': subjects,
        'teachers': teachers,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_subject_view(request, subject_id):
    subject = get_object_or_404(Subject, id=subject_id)
    active_centre = get_admin_centre(request)
    if active_centre and subject.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to edit this subject.')
        return redirect('admin_all_subjects')

    next_url = request.POST.get('next') or request.GET.get('next', '')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        class_id = request.POST.get('class_id', '').strip()
        teacher_ids = request.POST.getlist('teacher_ids') or ([request.POST.get('teacher_id')] if request.POST.get('teacher_id') else [])
        if name:
            try:
                target_class = subject.class_group
                if class_id:
                    candidate_class = get_object_or_404(ClassGroup, id=class_id)
                    if active_centre and candidate_class.centre != active_centre:
                        messages.error(request, 'Invalid class selected for your centre.')
                        return redirect('admin_edit_subject', subject_id=subject.id)
                    target_class = candidate_class

                subject.name = name
                subject.class_group = target_class
                subject.save()
                if request.POST.get('teachers_submitted') or teacher_ids:
                    assigned_teachers = User.objects.filter(id__in=teacher_ids, profile__role='teacher')
                    subject.teachers.set(assigned_teachers)
                messages.success(request, 'Subject updated successfully.')
                if next_url and next_url.startswith('/portal/'):
                    return redirect(next_url)
                return redirect('admin_subjects', class_id=subject.class_group.id)
            except Exception as e:
                messages.error(request, f'Failed to update subject: {e}')
        else:
            messages.error(request, 'Please fill in all fields.')
            
    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre).select_related('centre').order_by('name')
        teachers = filter_teachers_by_centre(
            User.objects.filter(profile__role='teacher'), active_centre
        ).select_related('profile', 'profile__centre').prefetch_related('profile__centres').order_by('first_name', 'username')
    else:
        classes = ClassGroup.objects.all().select_related('centre').order_by('name')
        teachers = User.objects.filter(profile__role='teacher').select_related('profile', 'profile__centre').prefetch_related('profile__centres').order_by('first_name', 'username')

    subject_teacher_ids = list(subject.teachers.values_list('id', flat=True))
    return render(request, 'tuition/admin_edit_subject.html', {
        'subject': subject,
        'classes': classes,
        'teachers': teachers,
        'subject_teacher_ids': subject_teacher_ids,
        'next_url': next_url,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin, login_url='admin_login')
def admin_working_days_view(request):

    import calendar
    from datetime import date, timedelta
    
    month = int(request.GET.get('month', timezone.now().month))
    year = int(request.GET.get('year', timezone.now().year))
    
    if request.method == 'POST':
        # Admin is saving the working days config for the month
        month = int(request.POST.get('month', month))
        year = int(request.POST.get('year', year))
        
        # Get number of days in the month
        num_days = calendar.monthrange(year, month)[1]
        
        for day in range(1, num_days + 1):
            current_date = date(year, month, day)
            is_working_day = request.POST.get(f'day_{day}') == 'on'
            note = request.POST.get(f'note_{day}', '')
            
            WorkingDay.objects.update_or_create(
                date=current_date,
                defaults={
                    'is_working_day': is_working_day,
                    'note': note
                }
            )
        messages.success(request, f'Working days configured for {calendar.month_name[month]} {year}.')
        return redirect(f"{request.path}?month={month}&year={year}")

    num_days = calendar.monthrange(year, month)[1]
    days_data = []
    
    # Pre-fill data
    existing_wd = {wd.date.day: wd for wd in WorkingDay.objects.filter(date__year=year, date__month=month)}
    
    for day in range(1, num_days + 1):
        current_date = date(year, month, day)
        is_weekend = current_date.weekday() >= 5 # 5=Sat, 6=Sun
        
        if day in existing_wd:
            is_working = existing_wd[day].is_working_day
            note = existing_wd[day].note
        else:
            # Default logic: all days are working days in a tuition centre
            is_working = True
            note = ''
            
        days_data.append({
            'day': day,
            'date': current_date,
            'day_name': current_date.strftime('%A'),
            'is_weekend': is_weekend,
            'is_working': is_working,
            'note': note
        })

    months = [{'value': i, 'name': calendar.month_name[i]} for i in range(1, 13)]

    context = {
        'days_data': days_data,
        'current_month': month,
        'current_year': year,
        'months': months
    }
    return render(request, 'tuition/admin_working_days.html', context)

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_subject_view(request, subject_id):
    subject = get_object_or_404(Subject, id=subject_id)
    active_centre = get_admin_centre(request)
    if active_centre and subject.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to delete this subject.')
        return redirect('admin_all_subjects')
    class_id = subject.class_group.id
    next_url = request.POST.get('next', '')
    if request.method == 'POST':
        subject.delete()
        messages.success(request, 'Subject deleted successfully.')
    if next_url and next_url.startswith('/portal/'):
        return redirect(next_url)
    return redirect('admin_subjects', class_id=class_id)

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_students_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        student_id = request.POST.get('student_id', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        class_id = request.POST.get('class_id')
        pin = request.POST.get('pin', '').strip()
        
        if all([student_id, first_name, last_name, class_id]):
            if not pin:
                pin = generate_pin()
            class_group = get_object_or_404(ClassGroup, id=class_id)
            Student.objects.create(
                student_id=student_id,
                first_name=first_name,
                last_name=last_name,
                class_group=class_group,
                pin=pin
            )
            messages.success(request, 'Student added successfully.')
        else:
            messages.error(request, 'Please fill in all required fields.')
        return redirect('admin_students')

    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre).prefetch_related('students')
    else:
        classes = ClassGroup.objects.all().prefetch_related('students')

    # Build class-wise student groups
    class_groups = []
    for cls in classes:
        class_students = cls.students.all().order_by('student_id')
        class_groups.append({'class': cls, 'students': class_students})

    all_classes = classes
    return render(request, 'tuition/admin_students.html', {
        'class_groups': class_groups,
        'classes': all_classes,
        'active_centre': active_centre,
    })


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_student_detail_view(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    active_centre = get_admin_centre(request)

    if active_centre and student.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to view this student.')
        return redirect('admin_students')

    return render(request, 'tuition/admin_student_detail.html', {
        'student': student,
        'active_centre': active_centre,
    })


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_student_view(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    active_centre = get_admin_centre(request)
    
    if active_centre and student.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to edit this student.')
        return redirect('admin_students')
        
    if request.method == 'POST':
        student_id_val = request.POST.get('student_id', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        class_id = request.POST.get('class_id')
        pin = request.POST.get('pin', '').strip()
        
        if all([student_id_val, first_name, last_name, class_id]):
            class_group = get_object_or_404(ClassGroup, id=class_id)
            if active_centre and class_group.centre != active_centre:
                messages.error(request, 'Invalid class group selection.')
            else:
                student.student_id = student_id_val
                student.first_name = first_name
                student.last_name = last_name
                student.class_group = class_group
                if pin:
                    student.pin = pin
                else:
                    if not student.pin:
                        student.pin = generate_pin()
                try:
                    student.save()
                    messages.success(request, 'Student updated successfully.')
                    return redirect('admin_students')
                except Exception as e:
                    messages.error(request, f'Failed to update student: {e}')
        else:
            messages.error(request, 'Please fill in all required fields.')
            
    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre)
    else:
        classes = ClassGroup.objects.all()
        
    return render(request, 'tuition/admin_edit_student.html', {
        'student': student,
        'classes': classes,
        'active_centre': active_centre
    })


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_student_view(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    active_centre = get_admin_centre(request)
    
    if active_centre and student.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to delete this student.')
        return redirect('admin_students')
        
    if request.method == 'POST':
        student.delete()
        messages.success(request, 'Student deleted successfully.')
        
    return redirect('admin_students')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_bulk_delete_students_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        student_ids = request.POST.getlist('selected_students')
        if student_ids:
            qs = Student.objects.filter(id__in=student_ids)
            if active_centre:
                qs = qs.filter(class_group__centre=active_centre)
            
            deleted_count = qs.count()
            if deleted_count > 0:
                qs.delete()
                messages.success(request, f'Successfully deleted {deleted_count} student(s).')
            else:
                messages.error(request, 'No valid students selected for deletion.')
        else:
            messages.warning(request, 'No students selected.')
            
    return redirect('admin_students')

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_exams_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        name = request.POST.get('name')
        class_id = request.POST.get('class_id')
        subject_id = request.POST.get('subject_id')
        max_marks = request.POST.get('max_marks')
        passing_marks = request.POST.get('passing_marks')
        date = request.POST.get('date')
        
        if all([name, class_id, max_marks, passing_marks, date]):
            try:
                class_group = get_object_or_404(ClassGroup, id=class_id)
                subject = None
                if subject_id:
                    subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
                Exam.objects.create(
                    name=name,
                    class_group=class_group,
                    subject=subject,
                    date=date,
                    max_marks=max_marks,
                    passing_marks=passing_marks,
                    created_by=request.user
                )
                messages.success(request, 'Exam created successfully.')
            except Exception as e:
                messages.error(request, f'Failed to create exam: {e}')
        else:
            messages.error(request, 'Please fill in all fields.')
        return redirect('admin_exams')
        
    if active_centre:
        exams = Exam.objects.filter(class_group__centre=active_centre)
        classes = ClassGroup.objects.filter(centre=active_centre)
        subjects = Subject.objects.filter(class_group__centre=active_centre)
    else:
        exams = Exam.objects.all()
        classes = ClassGroup.objects.all()
        subjects = Subject.objects.all()
    return render(request, 'tuition/admin_exams.html', {
        'exams': exams,
        'classes': classes,
        'subjects': subjects,
        'active_centre': active_centre
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_exam_view(request, exam_id):
    exam = get_object_or_404(Exam, id=exam_id)
    active_centre = get_admin_centre(request)
    
    if request.method == 'POST':
        name = request.POST.get('name')
        class_id = request.POST.get('class_id')
        subject_id = request.POST.get('subject_id')
        max_marks = request.POST.get('max_marks')
        passing_marks = request.POST.get('passing_marks')
        date = request.POST.get('date')
        
        if all([name, class_id, max_marks, passing_marks, date]):
            try:
                class_group = get_object_or_404(ClassGroup, id=class_id)
                subject = None
                if subject_id:
                    subject = get_object_or_404(Subject, id=subject_id, class_group=class_group)
                exam.name = name
                exam.class_group = class_group
                exam.subject = subject
                exam.max_marks = max_marks
                exam.passing_marks = passing_marks
                exam.date = date
                exam.save()
                messages.success(request, 'Exam updated successfully.')
                return redirect('admin_exams')
            except Exception as e:
                messages.error(request, f'Failed to update exam: {e}')
        else:
            messages.error(request, 'Please fill in all fields.')
            
    if active_centre:
        classes = ClassGroup.objects.filter(centre=active_centre)
        subjects = Subject.objects.filter(class_group__centre=active_centre)
    else:
        classes = ClassGroup.objects.all()
        subjects = Subject.objects.all()
        
    return render(request, 'tuition/admin_edit_exam.html', {
        'exam': exam,
        'classes': classes,
        'subjects': subjects
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_exam_view(request, exam_id):
    exam = get_object_or_404(Exam, id=exam_id)
    if request.method == 'POST':
        exam.delete()
        messages.success(request, 'Exam deleted successfully.')
    return redirect('admin_exams')

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_teachers_view(request):
    active_centre = get_admin_centre(request)
    branch_restricted = is_branch_restricted_admin(request)
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        password = request.POST.get('password')
        centre_ids = request.POST.getlist('centre_ids') or request.POST.getlist('centre_id')
        subject_ids = request.POST.getlist('subject_ids')
        hourly_rate_raw = request.POST.get('hourly_rate', '').strip()
        try:
            hourly_rate = Decimal(hourly_rate_raw) if hourly_rate_raw else Decimal('0.00')
            if hourly_rate < 0:
                hourly_rate = Decimal('0.00')
        except InvalidOperation:
            hourly_rate = Decimal('0.00')
        
        if branch_restricted:
            target_centres = [active_centre]
        elif centre_ids:
            target_centres = list(Centre.objects.filter(id__in=centre_ids))
        elif request.POST.get('centres_submitted'):
            target_centres = []
        elif active_centre:
            target_centres = [active_centre]
        else:
            first_centre = Centre.objects.first()
            target_centres = [first_centre] if first_centre else []
            
        if not branch_restricted and Centre.objects.exists() and not target_centres:
            messages.error(request, 'Please select at least one centre.')
            return redirect('admin_teachers')
            
        if all([username, password]):
            if not User.objects.filter(username=username).exists():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    password=password
                )
                profile = UserProfile.objects.create(
                    user=user,
                    role='teacher',
                    centre=target_centres[0] if target_centres else None,
                    hourly_rate=hourly_rate,
                )
                if target_centres:
                    profile.centres.set(target_centres)
                if subject_ids:
                    assigned_subjects = Subject.objects.filter(id__in=subject_ids)
                    user.assigned_subjects.set(assigned_subjects)
                messages.success(request, 'Teacher added successfully.')
            else:
                messages.error(request, 'Username already exists.')
        return redirect('admin_teachers')
        
    teachers_qs = User.objects.filter(profile__role='teacher').select_related(
        'profile', 'profile__centre'
    ).prefetch_related('profile__centres', 'assigned_subjects', 'assigned_subjects__class_group')
    if active_centre:
        teachers = filter_teachers_by_centre(teachers_qs, active_centre)
    else:
        teachers = teachers_qs

    if branch_restricted and active_centre:
        all_subjects = Subject.objects.filter(class_group__centre=active_centre).select_related('class_group', 'class_group__centre').order_by('class_group__name', 'name')
    else:
        all_subjects = Subject.objects.all().select_related('class_group', 'class_group__centre').order_by('class_group__name', 'name')

    return render(request, 'tuition/admin_teachers.html', {
        'teachers': teachers,
        'all_subjects': all_subjects,
        'active_centre': active_centre,
        'can_select_multiple_centres': not branch_restricted,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_bulk_teachers_view(request):
    active_centre = get_admin_centre(request)
    target_centre = active_centre or Centre.objects.first()
    
    if request.method == 'POST' and request.FILES.get('file'):
        csv_file = request.FILES['file']
        if not csv_file.name.endswith('.csv'):
            messages.error(request, 'Please upload a valid CSV file.')
            return redirect('admin_teachers')
            
        try:
            file_data = csv_file.read().decode('utf-8').splitlines()
            reader = csv.reader(file_data)
            next(reader, None) # Skip header
            
            count = 0
            for row in reader:
                if len(row) >= 5:
                    username, email, first_name, last_name, password = [item.strip() for item in row[:5]]
                    hourly_rate = Decimal('0.00')
                    if len(row) >= 6 and row[5].strip():
                        try:
                            parsed_rate = Decimal(row[5].strip())
                            if parsed_rate >= 0:
                                hourly_rate = parsed_rate
                        except InvalidOperation:
                            hourly_rate = Decimal('0.00')
                    if username and password and not User.objects.filter(username=username).exists():
                        user = User.objects.create_user(
                            username=username,
                            email=email,
                            first_name=first_name,
                            last_name=last_name,
                            password=password
                        )
                        profile = UserProfile.objects.create(
                            user=user, role='teacher', centre=target_centre, hourly_rate=hourly_rate
                        )
                        if target_centre:
                            profile.centres.add(target_centre)
                        count += 1
            messages.success(request, f'Successfully imported {count} teachers to {target_centre.name if target_centre else "default branch"}.')
        except Exception as e:
            messages.error(request, f'Error processing file: {str(e)}')
            
    return redirect('admin_teachers')

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_teacher_view(request, teacher_id):
    teacher = get_object_or_404(User, id=teacher_id, profile__role='teacher')
    
    # Check permissions
    active_centre = get_admin_centre(request)
    branch_restricted = is_branch_restricted_admin(request)
    if active_centre and not teacher.profile.get_centres().filter(id=active_centre.id).exists():
        messages.error(request, 'You do not have permission to edit this teacher.')
        return redirect('admin_teachers')
        
    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        centre_ids = request.POST.getlist('centre_ids') or request.POST.getlist('centre_id')
        subject_ids = request.POST.getlist('subject_ids')
        hourly_rate_raw = request.POST.get('hourly_rate', '').strip()
        
        if first_name:
            if not branch_restricted and Centre.objects.exists():
                selected_centres = list(Centre.objects.filter(id__in=centre_ids))
                if not selected_centres:
                    messages.error(request, 'Please select at least one centre.')
                    return redirect('admin_edit_teacher', teacher_id=teacher.id)
                teacher.profile.centre = selected_centres[0]
                teacher.profile.centres.set(selected_centres)
            if hourly_rate_raw != '':
                try:
                    rate_val = Decimal(hourly_rate_raw)
                    if rate_val >= 0:
                        teacher.profile.hourly_rate = rate_val
                except InvalidOperation:
                    pass
            teacher.profile.save()
            
            teacher.first_name = first_name
            teacher.last_name = last_name
            teacher.email = email
            if password:
                teacher.set_password(password)
            teacher.save()

            if request.POST.get('subjects_submitted') or subject_ids:
                assigned_subjects = Subject.objects.filter(id__in=subject_ids)
                teacher.assigned_subjects.set(assigned_subjects)
                    
            messages.success(request, 'Teacher updated successfully.')
            return redirect('admin_teachers')
        else:
            messages.error(request, 'First name is required.')
            
    all_centres = Centre.objects.all().order_by('name')
    teacher_centre_ids = list(teacher.profile.get_centres().values_list('id', flat=True))
    if branch_restricted and active_centre:
        all_subjects = Subject.objects.filter(class_group__centre=active_centre).select_related('class_group', 'class_group__centre').order_by('class_group__name', 'name')
    else:
        all_subjects = Subject.objects.all().select_related('class_group', 'class_group__centre').order_by('class_group__name', 'name')
    teacher_subject_ids = list(teacher.assigned_subjects.values_list('id', flat=True))
    return render(request, 'tuition/admin_edit_teacher.html', {
        'teacher': teacher,
        'all_centres': all_centres,
        'teacher_centre_ids': teacher_centre_ids,
        'all_subjects': all_subjects,
        'teacher_subject_ids': teacher_subject_ids,
        'active_centre': active_centre,
        'can_select_multiple_centres': not branch_restricted,
    })

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_teacher_view(request, teacher_id):
    teacher = get_object_or_404(User, id=teacher_id, profile__role='teacher')
    
    # Check permissions
    active_centre = get_admin_centre(request)
    if active_centre and not teacher.profile.get_centres().filter(id=active_centre.id).exists():
        messages.error(request, 'You do not have permission to delete this teacher.')
        return redirect('admin_teachers')
        
    if request.method == 'POST':
        teacher.delete()
        messages.success(request, 'Teacher deleted successfully.')
        
    return redirect('admin_teachers')

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_bulk_students_view(request):
    active_centre = get_admin_centre(request)
    target_centre = active_centre or Centre.objects.first()
    
    if request.method == 'POST' and request.FILES.get('file'):
        csv_file = request.FILES['file']
        if not csv_file.name.endswith('.csv'):
            messages.error(request, 'Please upload a valid CSV file.')
            return redirect('admin_students')
            
        try:
            file_data = csv_file.read().decode('utf-8').splitlines()
            reader = csv.reader(file_data)
            next(reader, None) # Skip header
            
            count = 0
            for row in reader:
                if len(row) >= 4:
                    student_id = row[0].strip()
                    first_name = row[1].strip()
                    last_name = row[2].strip()
                    class_name = row[3].strip()
                    pin = row[4].strip() if len(row) > 4 and row[4].strip() else generate_pin()
                    
                    if student_id and class_name and not Student.objects.filter(student_id=student_id).exists():
                        class_group, _ = ClassGroup.objects.get_or_create(name=class_name, centre=target_centre)
                        Student.objects.create(
                            student_id=student_id,
                            first_name=first_name,
                            last_name=last_name,
                            class_group=class_group,
                            pin=pin
                        )
                        count += 1
            messages.success(request, f'Successfully imported {count} students to {target_centre.name if target_centre else "default branch"}.')
        except Exception as e:
            messages.error(request, f'Error processing file: {str(e)}')
            
    return redirect('admin_students')


# Centre Management Views
@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_switch_centre_view(request, centre_id):
    if centre_id == 0:
        request.session['active_centre_id'] = None
        messages.success(request, 'Switched to All Centres.')
    else:
        centre = get_object_or_404(Centre, id=centre_id)
        request.session['active_centre_id'] = centre.id
        messages.success(request, f'Switched to {centre.name}.')
    
    referrer = request.META.get('HTTP_REFERER')
    if referrer:
        return redirect(referrer)
    return redirect('admin_dashboard')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_centres_view(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        code = request.POST.get('code', '').strip().upper()
        address = request.POST.get('address', '').strip()
        contact_number = request.POST.get('contact_number', '').strip()
        
        if name and code:
            if Centre.objects.filter(name__iexact=name).exists():
                messages.error(request, 'A centre with this name already exists.')
            elif Centre.objects.filter(code__iexact=code).exists():
                messages.error(request, 'A centre with this code already exists.')
            else:
                Centre.objects.create(name=name, code=code, address=address, contact_number=contact_number)
                messages.success(request, 'Centre added successfully.')
        else:
            messages.error(request, 'Name and code are required.')
        return redirect('admin_centres')
        
    centres = Centre.objects.all().order_by('name')
    for c in centres:
        c.student_count = Student.objects.filter(class_group__centre=c).count()
        c.staff_count = UserProfile.objects.filter(centre=c).count()
        
    return render(request, 'tuition/admin_centres.html', {'centres': centres})


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_edit_centre_view(request, centre_id):
    centre = get_object_or_404(Centre, id=centre_id)
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        code = request.POST.get('code', '').strip().upper()
        address = request.POST.get('address', '').strip()
        contact_number = request.POST.get('contact_number', '').strip()
        
        if name and code:
            if Centre.objects.filter(name__iexact=name).exclude(id=centre.id).exists():
                messages.error(request, 'A centre with this name already exists.')
            elif Centre.objects.filter(code__iexact=code).exclude(id=centre.id).exists():
                messages.error(request, 'A centre with this code already exists.')
            else:
                centre.name = name
                centre.code = code
                centre.address = address
                centre.contact_number = contact_number
                centre.save()
                messages.success(request, 'Centre updated successfully.')
                return redirect('admin_centres')
        else:
            messages.error(request, 'Name and code are required.')
            
    return render(request, 'tuition/admin_edit_centre.html', {'centre': centre})


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_delete_centre_view(request, centre_id):
    centre = get_object_or_404(Centre, id=centre_id)
    if request.method == 'POST':
        centre.delete()
        messages.success(request, 'Centre deleted successfully.')
    return redirect('admin_centres')


# --- Fee Management Views ---
import calendar
from .models import StudentFee, FeePayment

def _get_admin_fees_data(request):
    active_centre = get_admin_centre(request)
    now = timezone.now()

    centre_id = request.GET.get('centre_id', '').strip()
    class_id = request.GET.get('class_id', '').strip()
    month_param = request.GET.get('month', 'all').strip()
    year_param = request.GET.get('year', 'all').strip()
    status_filter = request.GET.get('status', 'all').strip()
    search_query = request.GET.get('q', '').strip()

    students_qs = Student.objects.filter(is_active=True).select_related('class_group', 'class_group__centre')
    classes_qs = ClassGroup.objects.all().select_related('centre').order_by('name')
    centres_qs = Centre.objects.all().order_by('name')

    if active_centre:
        students_qs = students_qs.filter(class_group__centre=active_centre)
        classes_qs = classes_qs.filter(centre=active_centre)
        centres_qs = centres_qs.filter(id=active_centre.id)
    elif centre_id:
        students_qs = students_qs.filter(class_group__centre_id=centre_id)
        classes_qs = classes_qs.filter(centre_id=centre_id)

    if class_id:
        students_qs = students_qs.filter(class_group_id=class_id)

    if search_query:
        students_qs = students_qs.filter(
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query) |
            Q(student_id__icontains=search_query) |
            Q(class_group__name__icontains=search_query)
        )

    students = list(students_qs.order_by('class_group__centre__name', 'class_group__name', 'first_name', 'last_name'))
    student_ids = [s.id for s in students]

    fees_qs = StudentFee.objects.filter(student_id__in=student_ids)
    payments_qs = FeePayment.objects.filter(student_id__in=student_ids)

    selected_month = 'all'
    if month_param != 'all':
        try:
            m = int(month_param)
            if 1 <= m <= 12:
                selected_month = m
                fees_qs = fees_qs.filter(month=m)
                payments_qs = payments_qs.filter(month=m)
        except ValueError:
            pass

    selected_year = 'all'
    if year_param != 'all':
        try:
            y = int(year_param)
            selected_year = y
            fees_qs = fees_qs.filter(year=y)
            payments_qs = payments_qs.filter(year=y)
        except ValueError:
            pass

    fixed_by_student = {
        row['student_id']: (row['total'] or Decimal('0.00'))
        for row in fees_qs.values('student_id').annotate(total=Sum('amount'))
    }
    paid_by_student = {
        row['student_id']: (row['total'] or Decimal('0.00'))
        for row in payments_qs.values('student_id').annotate(total=Sum('amount_paid'))
    }

    student_fee_rows = []
    centre_groups_map = {}
    grand_total_fixed = Decimal('0.00')
    grand_total_paid = Decimal('0.00')
    grand_total_pending = Decimal('0.00')

    for student in students:
        total_fixed = fixed_by_student.get(student.id, Decimal('0.00'))
        total_paid = paid_by_student.get(student.id, Decimal('0.00'))
        pending_fee = total_fixed - total_paid
        if pending_fee < 0:
            pending_fee = Decimal('0.00')

        if total_fixed == 0 and total_paid == 0:
            fee_status = 'not_set'
        elif pending_fee == 0:
            fee_status = 'paid'
        elif total_paid > 0:
            fee_status = 'partial'
        else:
            fee_status = 'pending'

        if status_filter == 'pending' and pending_fee <= 0:
            continue
        if status_filter == 'paid' and (fee_status != 'paid'):
            continue

        grand_total_fixed += total_fixed
        grand_total_paid += total_paid
        grand_total_pending += pending_fee

        row_data = {
            'student': student,
            'total_fixed': total_fixed,
            'total_paid': total_paid,
            'pending_fee': pending_fee,
            'status': fee_status,
        }
        student_fee_rows.append(row_data)

        centre = student.class_group.centre
        c_key = centre.id if centre else 0
        if c_key not in centre_groups_map:
            centre_groups_map[c_key] = {
                'centre': centre,
                'centre_name': centre.name if centre else 'Unassigned Centre',
                'centre_code': centre.code if centre else '',
                'rows': [],
                'total_fixed': Decimal('0.00'),
                'total_paid': Decimal('0.00'),
                'total_pending': Decimal('0.00'),
            }
        grp = centre_groups_map[c_key]
        grp['rows'].append(row_data)
        grp['total_fixed'] += total_fixed
        grp['total_paid'] += total_paid
        grp['total_pending'] += pending_fee

    centre_fee_groups = sorted(
        centre_groups_map.values(),
        key=lambda g: g['centre_name'].lower()
    )

    months = [(i, calendar.month_name[i]) for i in range(1, 13)]
    years = list(range(now.year - 2, now.year + 2))

    return {
        'student_fee_rows': student_fee_rows,
        'centre_fee_groups': centre_fee_groups,
        'centres_list': centres_qs,
        'classes': classes_qs,
        'active_centre': active_centre,
        'selected_centre_id': centre_id,
        'selected_class_id': class_id,
        'selected_month': selected_month,
        'selected_year': selected_year,
        'status_filter': status_filter,
        'search_query': search_query,
        'months': months,
        'years': years,
        'total_students_count': len(student_fee_rows),
        'grand_total_fixed': grand_total_fixed,
        'grand_total_paid': grand_total_paid,
        'grand_total_pending': grand_total_pending,
    }


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_fees_view(request):
    context = _get_admin_fees_data(request)
    return render(request, 'tuition/admin_fees.html', context)


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_fees_export_excel_view(request):
    import re
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    data = _get_admin_fees_data(request)
    groups = data['centre_fee_groups']

    wb = openpyxl.Workbook()
    ws = wb.active

    title_font = Font(bold=True, size=13, color='FFFFFF')
    title_fill = PatternFill(start_color='BE123C', end_color='BE123C', fill_type='solid')
    header_font = Font(bold=True, size=11, color='FFFFFF')
    header_fill = PatternFill(start_color='1F2937', end_color='1F2937', fill_type='solid')
    sub_font = Font(bold=True, size=10, color='111827')
    sub_fill = PatternFill(start_color='F3F4F6', end_color='F3F4F6', fill_type='solid')
    grand_font = Font(bold=True, size=11, color='065F46')
    grand_fill = PatternFill(start_color='D1FAE5', end_color='D1FAE5', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='E5E7EB'),
        right=Side(style='thin', color='E5E7EB'),
        top=Side(style='thin', color='E5E7EB'),
        bottom=Side(style='thin', color='E5E7EB'),
    )
    status_labels = {
        'paid': 'Paid',
        'partial': 'Partial',
        'pending': 'Pending',
        'not_set': 'Not Set',
    }

    period_parts = []
    if data['selected_month'] != 'all':
        period_parts.append(calendar.month_name[data['selected_month']])
    if data['selected_year'] != 'all':
        period_parts.append(str(data['selected_year']))
    period_label = ' '.join(period_parts) if period_parts else 'All Time'

    def _safe_sheet_name(raw_name, used):
        cleaned = re.sub(r'[:\\/?*\[\]]', '', raw_name).strip() or 'Fees'
        base = cleaned[:31]
        candidate = base
        idx = 2
        while candidate in used:
            suffix = f' ({idx})'
            candidate = f'{base[:31 - len(suffix)]}{suffix}'
            idx += 1
        used.add(candidate)
        return candidate

    def _populate_sheet(sheet, sheet_title, sheet_groups, include_grand_total=True):
        headers = ['Student ID', 'Student Name', 'Centre', 'Class', 'Total Fee (₹)', 'Paid (₹)', 'Pending Fee (₹)', 'Status']
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        t_cell = sheet.cell(row=1, column=1, value=f'ROOT Tuition — {sheet_title} ({period_label})')
        t_cell.font = title_font
        t_cell.fill = title_fill
        t_cell.alignment = Alignment(horizontal='left', vertical='center')
        sheet.row_dimensions[1].height = 26

        for col_idx, h in enumerate(headers, start=1):
            c = sheet.cell(row=2, column=col_idx, value=h)
            c.font = header_font
            c.fill = header_fill
            c.alignment = Alignment(horizontal='right' if col_idx in (5, 6, 7) else 'left', vertical='center')
            c.border = thin_border
        sheet.row_dimensions[2].height = 22

        row_idx = 3
        tot_fixed = Decimal('0.00')
        tot_paid = Decimal('0.00')
        tot_pending = Decimal('0.00')

        for grp in sheet_groups:
            for item in grp['rows']:
                st = item['student']
                vals = [
                    st.student_id,
                    st.full_name,
                    grp['centre_name'],
                    st.class_group.name,
                    float(item['total_fixed']),
                    float(item['total_paid']),
                    float(item['pending_fee']),
                    status_labels.get(item['status'], item['status']),
                ]
                for col_idx, val in enumerate(vals, start=1):
                    cell = sheet.cell(row=row_idx, column=col_idx, value=val)
                    cell.border = thin_border
                    if col_idx in (5, 6, 7):
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal='right')
                row_idx += 1

            # Centre subtotal row
            sub_vals = ['', '', f"{grp['centre_name']} Subtotal", f"{len(grp['rows'])} student(s)",
                        float(grp['total_fixed']), float(grp['total_paid']), float(grp['total_pending']), '']
            for col_idx, val in enumerate(sub_vals, start=1):
                cell = sheet.cell(row=row_idx, column=col_idx, value=val)
                cell.font = sub_font
                cell.fill = sub_fill
                cell.border = thin_border
                if col_idx in (5, 6, 7):
                    cell.number_format = '#,##0.00'
                    cell.alignment = Alignment(horizontal='right')
            row_idx += 1

            tot_fixed += grp['total_fixed']
            tot_paid += grp['total_paid']
            tot_pending += grp['total_pending']

        if include_grand_total and len(sheet_groups) > 1:
            grand_vals = ['', '', 'GRAND TOTAL', f"{sum(len(g['rows']) for g in sheet_groups)} student(s)",
                          float(tot_fixed), float(tot_paid), float(tot_pending), '']
            for col_idx, val in enumerate(grand_vals, start=1):
                cell = sheet.cell(row=row_idx, column=col_idx, value=val)
                cell.font = grand_font
                cell.fill = grand_fill
                cell.border = thin_border
                if col_idx in (5, 6, 7):
                    cell.number_format = '#,##0.00'
                    cell.alignment = Alignment(horizontal='right')

        # Auto-fit column widths
        col_widths = [14, 24, 18, 18, 16, 16, 16, 12]
        for idx, width in enumerate(col_widths, start=1):
            col_letter = openpyxl.utils.get_column_letter(idx)
            sheet.column_dimensions[col_letter].width = width

    used_names = set()
    if len(groups) == 1:
        ws.title = _safe_sheet_name(groups[0]['centre_name'], used_names)
        _populate_sheet(ws, f"Fee Report — {groups[0]['centre_name']}", groups, include_grand_total=False)
        filename_slug = re.sub(r'[^A-Za-z0-9_-]+', '_', groups[0]['centre_name']).strip('_') or 'centre'
    else:
        ws.title = _safe_sheet_name('All Centres', used_names)
        _populate_sheet(ws, 'Fee Report (All Centres)', groups, include_grand_total=True)
        for grp in groups:
            c_ws = wb.create_sheet(title=_safe_sheet_name(grp['centre_name'], used_names))
            _populate_sheet(c_ws, f"Fee Report — {grp['centre_name']}", [grp], include_grand_total=False)
        filename_slug = 'all_centres'

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    today_str = timezone.now().date().strftime('%Y-%m-%d')
    response = HttpResponse(
        output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="fees_{filename_slug}_{today_str}.xlsx"'
    return response

@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_student_fees_view(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    active_centre = get_admin_centre(request)

    if active_centre and student.class_group.centre != active_centre:
        messages.error(request, 'You do not have permission to manage fees for this student.')
        return redirect('admin_students')

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'fix_fee':
            month = int(request.POST.get('month', 1))
            year = int(request.POST.get('year', timezone.now().year))
            amount = Decimal(request.POST.get('amount') or '0.00')
            try:
                StudentFee.objects.update_or_create(
                    student=student, month=month, year=year,
                    defaults={'amount': amount}
                )
                messages.success(request, f'Fixed monthly fee for {calendar.month_name[month]} {year} set to ₹{amount}.')
            except Exception as e:
                messages.error(request, f'Failed to fix monthly fee: {e}')
                
        elif action == 'record_payment':
            month = int(request.POST.get('month', 1))
            year = int(request.POST.get('year', timezone.now().year))
            amount_paid = Decimal(request.POST.get('amount_paid') or '0.00')
            payment_date = request.POST.get('payment_date') or timezone.now().date()
            payment_method = request.POST.get('payment_method', 'Cash')
            remarks = request.POST.get('remarks', '')
            try:
                FeePayment.objects.create(
                    student=student, month=month, year=year,
                    amount_paid=amount_paid, payment_date=payment_date,
                    payment_method=payment_method, remarks=remarks
                )
                messages.success(request, f'Payment of ₹{amount_paid} recorded for {calendar.month_name[month]} {year}.')
            except Exception as e:
                messages.error(request, f'Failed to record payment: {e}')
                
        elif action == 'delete_fee':
            fee_id = request.POST.get('fee_id')
            fee = get_object_or_404(StudentFee, id=fee_id, student=student)
            month_name = calendar.month_name[fee.month]
            year_val = fee.year
            fee.delete()
            messages.success(request, f'Fixed fee for {month_name} {year_val} deleted.')
            
        elif action == 'delete_payment':
            payment_id = request.POST.get('payment_id')
            payment = get_object_or_404(FeePayment, id=payment_id, student=student)
            payment.delete()
            messages.success(request, 'Payment transaction successfully revoked.')
            
        return redirect('admin_student_fees', student_id=student.id)

    # Fetch fee and payment history
    assigned_fees = StudentFee.objects.filter(student=student).order_by('-year', '-month')
    payments = FeePayment.objects.filter(student=student).order_by('-payment_date', '-created_at')

    # Calculate monthly summary
    months_keys = set()
    for fee in assigned_fees:
        months_keys.add((fee.month, fee.year))
    for pmt in payments:
        months_keys.add((pmt.month, pmt.year))

    monthly_summary = []
    for month, year in months_keys:
        fee_obj = assigned_fees.filter(month=month, year=year).first()
        fixed_amount = fee_obj.amount if fee_obj else Decimal('0.00')
        
        pmts = payments.filter(month=month, year=year)
        total_paid_for_month = pmts.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
        due_amount = fixed_amount - total_paid_for_month
        
        if fixed_amount == 0:
            status = 'Extra Payment'
        elif due_amount <= 0:
            status = 'Paid'
        elif total_paid_for_month == 0:
            status = 'Unpaid'
        else:
            status = 'Partially Paid'
            
        monthly_summary.append({
            'month': month,
            'year': year,
            'month_name': calendar.month_name[month],
            'fixed_amount': fixed_amount,
            'total_paid': total_paid_for_month,
            'due_amount': due_amount,
            'status': status,
            'fee_id': fee_obj.id if fee_obj else None
        })

    # Sort summary descending by year and month
    monthly_summary.sort(key=lambda x: (x['year'], x['month']), reverse=True)

    # Global metrics
    total_fixed = assigned_fees.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    total_paid = payments.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
    total_due = total_fixed - total_paid

    # Selection lists
    months_list = [{'value': i, 'name': calendar.month_name[i]} for i in range(1, 13)]
    current_year = timezone.now().year
    years_list = range(current_year - 1, current_year + 3)

    return render(request, 'tuition/admin_student_fees.html', {
        'student': student,
        'assigned_fees': assigned_fees,
        'payments': payments,
        'monthly_summary': monthly_summary,
        'total_fixed': total_fixed,
        'total_paid': total_paid,
        'total_due': total_due,
        'months_list': months_list,
        'years_list': years_list,
        'active_centre': active_centre,
    })


def parent_fee_details_view(request):
    student_id = request.session.get('logged_in_student')
    if not student_id:
        return redirect('parent_login')
        
    student = get_object_or_404(Student, id=student_id)
    
    # Fetch fee and payment history
    assigned_fees = StudentFee.objects.filter(student=student).order_by('-year', '-month')
    payments = FeePayment.objects.filter(student=student).order_by('-payment_date', '-created_at')

    # Calculate monthly summary
    months_keys = set()
    for fee in assigned_fees:
        months_keys.add((fee.month, fee.year))
    for pmt in payments:
        months_keys.add((pmt.month, pmt.year))

    monthly_summary = []
    for month, year in months_keys:
        fee_obj = assigned_fees.filter(month=month, year=year).first()
        fixed_amount = fee_obj.amount if fee_obj else Decimal('0.00')
        
        pmts = payments.filter(month=month, year=year)
        total_paid_for_month = pmts.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
        due_amount = fixed_amount - total_paid_for_month
        
        if fixed_amount == 0:
            status = 'Extra Payment'
        elif due_amount <= 0:
            status = 'Paid'
        elif total_paid_for_month == 0:
            status = 'Unpaid'
        else:
            status = 'Partially Paid'
            
        monthly_summary.append({
            'month': month,
            'year': year,
            'month_name': calendar.month_name[month],
            'fixed_amount': fixed_amount,
            'total_paid': total_paid_for_month,
            'due_amount': due_amount,
            'status': status
        })

    # Sort summary descending by year and month
    monthly_summary.sort(key=lambda x: (x['year'], x['month']), reverse=True)

    # Global metrics
    total_fixed = assigned_fees.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    total_paid = payments.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
    total_due = total_fixed - total_paid

    return render(request, 'tuition/parent_fee_details.html', {
        'student': student,
        'payments': payments,
        'monthly_summary': monthly_summary,
        'total_fixed': total_fixed,
        'total_paid': total_paid,
        'total_due': total_due,
    })


def guidelines_view(request):
    show_parent = False
    show_admin = False
    
    if 'logged_in_student' in request.session:
        show_parent = True
    elif request.user.is_authenticated:
        show_admin = True
    else:
        # Default fallback
        show_parent = True
        
    return render(request, 'tuition/guidelines.html', {
        'show_parent': show_parent,
        'show_admin': show_admin
    })


# --- Teacher Self-Attendance & Admin Approval / Salary Views ---

def _format_minutes(total_minutes):
    hours, rem = divmod(int(total_minutes), 60)
    if hours and rem:
        return f"{hours}h {rem}m"
    elif hours:
        return f"{hours}h"
    return f"{rem}m"


@login_required(login_url='teacher_login')
def teacher_self_attendance_view(request):
    profile = getattr(request.user, 'profile', None)
    if not (request.user.is_superuser or request.user.is_staff or (profile and profile.role in ['teacher', 'admin'])):
        messages.error(request, 'Access denied. Teacher account required.')
        return redirect('landing_page')

    if profile:
        assigned_centres = list(profile.get_centres())
    else:
        assigned_centres = list(Centre.objects.all().order_by('name'))

    if profile and profile.role == 'teacher':
        direct_subjects = Subject.objects.filter(teachers=request.user).select_related(
            'class_group', 'class_group__centre'
        )
        if direct_subjects.exists():
            assigned_subjects = direct_subjects.distinct().order_by('class_group__name', 'name')
        else:
            subject_filter = Q(class_group__teacher=request.user)
            if assigned_centres:
                subject_filter |= Q(class_group__centre__in=assigned_centres)
            assigned_subjects = Subject.objects.filter(subject_filter).select_related(
                'class_group', 'class_group__centre'
            ).distinct().order_by('class_group__name', 'name')
    else:
        assigned_subjects = Subject.objects.all().select_related(
            'class_group', 'class_group__centre'
        ).order_by('class_group__name', 'name')

    today = timezone.now().date()

    if request.method == 'POST':
        from datetime import datetime
        date_str = request.POST.get('date', '').strip()
        time_in_str = request.POST.get('time_in', '').strip()
        time_out_str = request.POST.get('time_out', '').strip()
        centre_id = request.POST.get('centre_id', '').strip()
        subject_id = request.POST.get('subject_id', '').strip()
        other_subject = request.POST.get('other_subject', '').strip()
        portion = request.POST.get('portion', '').strip()

        # Resolve centre
        selected_centre = None
        if len(assigned_centres) == 1:
            selected_centre = assigned_centres[0]
        elif len(assigned_centres) > 1:
            if not centre_id:
                messages.error(request, 'Please select a centre.')
                return redirect('teacher_self_attendance')
            allowed_ids = {c.id for c in assigned_centres}
            try:
                cid = int(centre_id)
            except ValueError:
                cid = None
            if cid not in allowed_ids:
                messages.error(request, 'Selected centre is not assigned to your account.')
                return redirect('teacher_self_attendance')
            selected_centre = next((c for c in assigned_centres if c.id == cid), None)
        elif centre_id:
            selected_centre = Centre.objects.filter(id=centre_id).first()

        # Parse date & times
        try:
            att_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else today
        except ValueError:
            messages.error(request, 'Invalid date format.')
            return redirect('teacher_self_attendance')

        try:
            t_in = datetime.strptime(time_in_str[:5], '%H:%M').time()
            t_out = datetime.strptime(time_out_str[:5], '%H:%M').time()
        except ValueError:
            messages.error(request, 'Please enter valid Time In and Time Out values.')
            return redirect('teacher_self_attendance')

        if t_out <= t_in:
            messages.error(request, 'Time Out must be later than Time In.')
            return redirect('teacher_self_attendance')

        # Resolve subject or other subject
        selected_subject = None
        if subject_id == 'other' or not subject_id:
            if not other_subject:
                messages.error(request, 'Please enter the subject name when selecting Other.')
                return redirect('teacher_self_attendance')
        else:
            selected_subject = assigned_subjects.filter(id=subject_id).first()
            if not selected_subject:
                messages.error(request, 'Invalid subject selected.')
                return redirect('teacher_self_attendance')
            other_subject = ''

        if not portion:
            messages.error(request, 'Please describe the portion covered.')
            return redirect('teacher_self_attendance')

        TeacherAttendance.objects.create(
            teacher=request.user,
            centre=selected_centre,
            date=att_date,
            time_in=t_in,
            time_out=t_out,
            subject=selected_subject,
            other_subject=other_subject,
            portion=portion,
            status='pending',
        )
        messages.success(request, 'Attendance marked successfully and sent for admin approval.')
        return redirect('teacher_self_attendance')

    my_attendances = TeacherAttendance.objects.filter(teacher=request.user).select_related(
        'centre', 'subject', 'subject__class_group', 'approved_by'
    )
    pending_count = my_attendances.filter(status='pending').count()
    approved_this_month = my_attendances.filter(
        status='approved', date__year=today.year, date__month=today.month
    )
    approved_month_minutes = sum(a.duration_minutes for a in approved_this_month)
    approved_month_hours = (Decimal(approved_month_minutes) / Decimal(60)).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )
    hourly_rate = profile.hourly_rate if profile else Decimal('0.00')
    approved_month_salary = (approved_month_hours * hourly_rate).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )

    return render(request, 'tuition/teacher_self_attendance.html', {
        'assigned_centres': assigned_centres,
        'assigned_subjects': assigned_subjects,
        'my_attendances': my_attendances,
        'today': today,
        'pending_count': pending_count,
        'approved_month_count': approved_this_month.count(),
        'approved_month_hours': approved_month_hours,
        'approved_month_display': _format_minutes(approved_month_minutes),
        'approved_month_salary': approved_month_salary,
    })


@login_required(login_url='teacher_login')
def teacher_delete_attendance_view(request, attendance_id):
    entry = get_object_or_404(TeacherAttendance, id=attendance_id, teacher=request.user)
    if request.method == 'POST':
        if entry.status != 'pending':
            messages.error(request, 'Only pending attendance entries can be deleted.')
        else:
            entry.delete()
            messages.success(request, 'Pending attendance entry removed.')
    return redirect('teacher_self_attendance')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_teacher_attendance_view(request):
    import calendar
    active_centre = get_admin_centre(request)
    now = timezone.now()

    month_param = request.GET.get('month', str(now.month))
    year_param = request.GET.get('year', str(now.year))
    teacher_id = request.GET.get('teacher_id', '').strip()
    active_tab = request.GET.get('tab', '').strip()

    try:
        selected_year = int(year_param)
    except ValueError:
        selected_year = now.year

    if month_param == 'all':
        selected_month = 'all'
    else:
        try:
            selected_month = int(month_param)
            if selected_month < 1 or selected_month > 12:
                selected_month = now.month
        except ValueError:
            selected_month = now.month

    base_qs = TeacherAttendance.objects.select_related(
        'teacher', 'teacher__profile', 'centre', 'subject', 'subject__class_group', 'approved_by'
    )
    teachers_qs = User.objects.filter(profile__role='teacher').select_related(
        'profile', 'profile__centre'
    ).prefetch_related('profile__centres').order_by('first_name', 'username')

    if active_centre:
        base_qs = base_qs.filter(centre=active_centre)
        teachers_qs = filter_teachers_by_centre(teachers_qs, active_centre)

    if teacher_id:
        base_qs = base_qs.filter(teacher_id=teacher_id)

    pending_list = base_qs.filter(status='pending')

    period_qs = base_qs.filter(date__year=selected_year)
    if selected_month != 'all':
        period_qs = period_qs.filter(date__month=selected_month)

    approved_list = list(period_qs.filter(status='approved'))
    rejected_list = list(period_qs.filter(status='rejected'))

    # Build salary breakdown per teacher from approved entries
    teacher_stats = {}
    target_teachers = teachers_qs.filter(id=teacher_id) if teacher_id else teachers_qs
    for t in target_teachers:
        rate = t.profile.hourly_rate if hasattr(t, 'profile') else Decimal('0.00')
        teacher_stats[t.id] = {
            'teacher': t,
            'sessions': 0,
            'total_minutes': 0,
            'hourly_rate': rate,
        }

    for entry in approved_list:
        t = entry.teacher
        if t.id not in teacher_stats:
            rate = t.profile.hourly_rate if hasattr(t, 'profile') else Decimal('0.00')
            teacher_stats[t.id] = {
                'teacher': t,
                'sessions': 0,
                'total_minutes': 0,
                'hourly_rate': rate,
            }
        teacher_stats[t.id]['sessions'] += 1
        teacher_stats[t.id]['total_minutes'] += entry.duration_minutes

    salary_rows = []
    grand_total_minutes = 0
    grand_total_salary = Decimal('0.00')

    for stat in teacher_stats.values():
        mins = stat['total_minutes']
        hours_dec = (Decimal(mins) / Decimal(60)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        rate = stat['hourly_rate']
        salary = (hours_dec * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        grand_total_minutes += mins
        grand_total_salary += salary
        salary_rows.append({
            'teacher': stat['teacher'],
            'sessions': stat['sessions'],
            'total_minutes': mins,
            'total_hours': hours_dec,
            'hours_display': _format_minutes(mins),
            'hourly_rate': rate,
            'salary': salary,
        })

    salary_rows.sort(key=lambda r: (-r['total_minutes'], r['teacher'].first_name.lower(), r['teacher'].username.lower()))
    grand_total_hours = (Decimal(grand_total_minutes) / Decimal(60)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    if active_tab not in ['pending', 'approved', 'salary']:
        active_tab = 'pending' if pending_list.exists() else 'approved'

    months = [(i, calendar.month_name[i]) for i in range(1, 13)]
    years = list(range(now.year - 2, now.year + 2))

    return render(request, 'tuition/admin_teacher_attendance.html', {
        'pending_list': pending_list,
        'approved_list': approved_list,
        'rejected_list': rejected_list,
        'salary_rows': salary_rows,
        'teachers': teachers_qs,
        'active_centre': active_centre,
        'selected_month': selected_month,
        'selected_year': selected_year,
        'selected_teacher_id': teacher_id,
        'active_tab': active_tab,
        'months': months,
        'years': years,
        'pending_count': pending_list.count(),
        'approved_count': len(approved_list),
        'grand_total_hours': grand_total_hours,
        'grand_total_hours_display': _format_minutes(grand_total_minutes),
        'grand_total_salary': grand_total_salary,
    })


def _redirect_admin_teacher_attendance(request, default_tab='pending'):
    next_url = request.POST.get('next') or request.META.get('HTTP_REFERER')
    if next_url and '/portal/teacher-attendance/' in next_url:
        return redirect(next_url)
    return redirect(f"{reverse('admin_teacher_attendance')}?tab={default_tab}")


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_approve_teacher_attendance_view(request, attendance_id):
    entry = get_object_or_404(TeacherAttendance, id=attendance_id)
    active_centre = get_admin_centre(request)
    if active_centre and entry.centre != active_centre:
        messages.error(request, 'You do not have permission to approve this attendance record.')
        return redirect('admin_teacher_attendance')

    if request.method == 'POST':
        entry.status = 'approved'
        entry.approved_by = request.user
        entry.approved_at = timezone.now()
        entry.admin_remarks = request.POST.get('admin_remarks', '').strip()
        entry.save()
        messages.success(request, f"Approved attendance for {entry.teacher.get_full_name() or entry.teacher.username} ({entry.date}).")
    return _redirect_admin_teacher_attendance(request, default_tab='pending')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_reject_teacher_attendance_view(request, attendance_id):
    entry = get_object_or_404(TeacherAttendance, id=attendance_id)
    active_centre = get_admin_centre(request)
    if active_centre and entry.centre != active_centre:
        messages.error(request, 'You do not have permission to reject this attendance record.')
        return redirect('admin_teacher_attendance')

    if request.method == 'POST':
        entry.status = 'rejected'
        entry.approved_by = request.user
        entry.approved_at = timezone.now()
        entry.admin_remarks = request.POST.get('admin_remarks', '').strip()
        entry.save()
        messages.success(request, f"Rejected attendance for {entry.teacher.get_full_name() or entry.teacher.username} ({entry.date}).")
    return _redirect_admin_teacher_attendance(request, default_tab='pending')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_approve_all_teacher_attendance_view(request):
    active_centre = get_admin_centre(request)
    if request.method == 'POST':
        qs = TeacherAttendance.objects.filter(status='pending')
        if active_centre:
            qs = qs.filter(centre=active_centre)
        updated = qs.update(
            status='approved',
            approved_by=request.user,
            approved_at=timezone.now(),
        )
        messages.success(request, f'Approved {updated} pending teacher attendance record(s).')
    return _redirect_admin_teacher_attendance(request, default_tab='approved')


@login_required(login_url='admin_login')
@user_passes_test(is_admin)
def admin_update_teacher_rate_view(request, teacher_id):
    teacher = get_object_or_404(User, id=teacher_id, profile__role='teacher')
    active_centre = get_admin_centre(request)
    if active_centre and not teacher.profile.get_centres().filter(id=active_centre.id).exists():
        messages.error(request, 'You do not have permission to update this teacher.')
        return redirect('admin_teacher_attendance')

    if request.method == 'POST':
        raw_rate = request.POST.get('hourly_rate', '').strip()
        try:
            rate = Decimal(raw_rate)
            if rate < 0:
                raise InvalidOperation
            teacher.profile.hourly_rate = rate.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            teacher.profile.save(update_fields=['hourly_rate'])
            messages.success(request, f"Updated hourly rate for {teacher.get_full_name() or teacher.username} to ₹{teacher.profile.hourly_rate}/hr.")
        except InvalidOperation:
            messages.error(request, 'Please enter a valid non-negative hourly rate.')
    return _redirect_admin_teacher_attendance(request, default_tab='salary')


