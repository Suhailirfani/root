from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from tuition.models import Centre, UserProfile, ClassGroup, Student, Exam, Subject, MarkEntry, Attendance, HomeTask, TeacherAttendance, StudentFee, FeePayment

class MultiCentreTests(TestCase):
    def setUp(self):
        # 1. Create Centres
        self.town_branch = Centre.objects.create(name="Town Branch", code="TB", contact_number="123456", address="Town Road")
        self.city_branch = Centre.objects.create(name="City Branch", code="CB", contact_number="789012", address="City Square")
        
        # 2. Create Users
        self.admin_user = User.objects.create_superuser(username="admin", email="admin@test.com", password="adminpassword")
        self.admin_profile = UserProfile.objects.create(user=self.admin_user, role="admin", centre=None) # Global admin
        
        self.teacher_town = User.objects.create_user(username="teachertown", password="teacherpassword")
        self.teacher_town_profile = UserProfile.objects.create(user=self.teacher_town, role="teacher", centre=self.town_branch)
        
        self.teacher_city = User.objects.create_user(username="teachercity", password="teacherpassword")
        self.teacher_city_profile = UserProfile.objects.create(user=self.teacher_city, role="teacher", centre=self.city_branch)
        
        # 3. Create ClassGroups
        self.class_town = ClassGroup.objects.create(name="Grade 10", centre=self.town_branch, teacher=self.teacher_town)
        self.class_town_2 = ClassGroup.objects.create(name="Grade 11", centre=self.town_branch, teacher=None)
        self.class_city = ClassGroup.objects.create(name="Grade 10", centre=self.city_branch, teacher=self.teacher_city)
        
        # 4. Create Students
        self.student_town = Student.objects.create(student_id="STU001", first_name="John", last_name="Doe", class_group=self.class_town, pin="1234")
        self.student_city = Student.objects.create(student_id="STU002", first_name="Jane", last_name="Smith", class_group=self.class_city, pin="5678")
        
        # Initialize clients
        self.admin_client = Client()
        self.admin_client.login(username="admin", password="adminpassword")
        
        self.teacher_town_client = Client()
        self.teacher_town_client.login(username="teachertown", password="teacherpassword")
 
    def test_centre_crud(self):
        # View Centres
        response = self.admin_client.get(reverse('admin_centres'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Town Branch")
        self.assertContains(response, "City Branch")
        
        # Create Centre
        response = self.admin_client.post(reverse('admin_centres'), {
            'name': 'New Branch',
            'code': 'NB',
            'contact_number': '555555',
            'address': 'New Street'
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Centre.objects.filter(name="New Branch").exists())
        
        # Edit Centre
        new_centre = Centre.objects.get(name="New Branch")
        response = self.admin_client.post(reverse('admin_edit_centre', args=[new_centre.id]), {
            'name': 'Updated Branch',
            'code': 'UB',
            'contact_number': '666666',
            'address': 'Updated Street'
        })
        self.assertEqual(response.status_code, 302)
        new_centre.refresh_from_db()
        self.assertEqual(new_centre.name, "Updated Branch")
        
        # Delete Centre
        response = self.admin_client.post(reverse('admin_delete_centre', args=[new_centre.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Centre.objects.filter(name="Updated Branch").exists())

    def test_centre_switching_and_filtering(self):
        # 1. Default (All Centres)
        response = self.admin_client.get(reverse('admin_dashboard'))
        self.assertEqual(response.status_code, 200)
        # Should show total of both centres
        self.assertEqual(response.context['total_students'], 2)
        
        # 2. Switch to Town Branch
        response = self.admin_client.get(reverse('admin_switch_centre', args=[self.town_branch.id]))
        self.assertEqual(response.status_code, 302)
        
        # Check Dashboard shows only Town branch students
        response = self.admin_client.get(reverse('admin_dashboard'))
        self.assertEqual(response.context['total_students'], 1)
        
        # Check Classes view shows only Town branch classes
        response = self.admin_client.get(reverse('admin_classes'))
        self.assertEqual(len(response.context['classes']), 2)
        for class_group in response.context['classes']:
            self.assertEqual(class_group.centre, self.town_branch)
        
        # 3. Switch to City Branch
        self.admin_client.get(reverse('admin_switch_centre', args=[self.city_branch.id]))
        response = self.admin_client.get(reverse('admin_dashboard'))
        self.assertEqual(response.context['total_students'], 1)

    def test_teacher_isolation(self):
        # Teacher Town login should see all classes in Town branch (now 2 classes)
        response = self.teacher_town_client.get(reverse('teacher_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['classes']), 2)
        for class_group in response.context['classes']:
            self.assertEqual(class_group.centre, self.town_branch)
        
        # Trying to access City Branch class attendance should return 404 (isolation!)
        response = self.teacher_town_client.get(reverse('mark_attendance', args=[self.class_city.id]))
        self.assertEqual(response.status_code, 404)
        
        # Accessing own Town class attendance should succeed
        response = self.teacher_town_client.get(reverse('mark_attendance', args=[self.class_town.id]))
        self.assertEqual(response.status_code, 200)

    def test_student_crud(self):
        # 1. View students list
        response = self.admin_client.get(reverse('admin_students'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "John Doe")
        self.assertContains(response, "Jane Smith")
        
        # 2. Add Student with PIN
        response = self.admin_client.post(reverse('admin_students'), {
            'student_id': 'STU003',
            'first_name': 'Alice',
            'last_name': 'Brown',
            'class_id': self.class_town.id,
            'pin': '9999'
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Student.objects.filter(student_id="STU003", pin="9999").exists())
        
        # 3. Add Student with empty PIN (should auto-generate)
        response = self.admin_client.post(reverse('admin_students'), {
            'student_id': 'STU004',
            'first_name': 'Bob',
            'last_name': 'White',
            'class_id': self.class_town.id,
            'pin': ''
        })
        self.assertEqual(response.status_code, 302)
        created_student = Student.objects.get(student_id="STU004")
        self.assertEqual(len(created_student.pin), 4)
        self.assertTrue(created_student.pin.isdigit())
        
        # 4. Edit Student
        response = self.admin_client.post(reverse('admin_edit_student', args=[created_student.id]), {
            'student_id': 'STU004-UPD',
            'first_name': 'Bobby',
            'last_name': 'White',
            'class_id': self.class_town_2.id,
            'pin': '8888'
        })
        self.assertEqual(response.status_code, 302)
        created_student.refresh_from_db()
        self.assertEqual(created_student.student_id, "STU004-UPD")
        self.assertEqual(created_student.first_name, "Bobby")
        self.assertEqual(created_student.class_group, self.class_town_2)
        self.assertEqual(created_student.pin, "8888")
        
        # 5. Delete Student
        response = self.admin_client.post(reverse('admin_delete_student', args=[created_student.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Student.objects.filter(id=created_student.id).exists())

    def test_student_detail_view(self):
        # 1. View student detail page (own centre student)
        response = self.admin_client.get(reverse('admin_student_detail', args=[self.student_town.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student_town.full_name)
        self.assertContains(response, self.student_town.pin)
        
        # 2. Switch to City Branch (now student_town is outside active centre)
        self.admin_client.get(reverse('admin_switch_centre', args=[self.city_branch.id]))
        response = self.admin_client.get(reverse('admin_student_detail', args=[self.student_town.id]))
        # Should redirect back to admin_students with error
        self.assertEqual(response.status_code, 302)
        
        # 3. Requesting a non-existent student should return 404
        response = self.admin_client.get(reverse('admin_student_detail', args=[99999]))
        self.assertEqual(response.status_code, 404)

    def test_student_bulk_delete(self):
        student3 = Student.objects.create(student_id="STU003", first_name="A", last_name="B", class_group=self.class_town, pin="1111")
        student4 = Student.objects.create(student_id="STU004", first_name="C", last_name="D", class_group=self.class_town, pin="2222")
        
        # Bulk delete student3 and student4
        response = self.admin_client.post(reverse('admin_bulk_delete_students'), {
            'selected_students': [student3.id, student4.id]
        })
        self.assertEqual(response.status_code, 302)
        
        self.assertFalse(Student.objects.filter(id=student3.id).exists())
        self.assertFalse(Student.objects.filter(id=student4.id).exists())
        # Make sure STU001 is not deleted
        self.assertTrue(Student.objects.filter(id=self.student_town.id).exists())

    def test_class_crud(self):
        # 1. View classes page as global admin
        response = self.admin_client.get(reverse('admin_classes'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.class_town.name)
        self.assertContains(response, self.class_city.name)
        self.assertIn(self.teacher_town, list(response.context['teachers']))

        # 1b. Create new class with an assigned teacher
        create_resp = self.admin_client.post(reverse('admin_classes'), {
            'name': 'Grade 12 Physics',
            'centre_id': self.town_branch.id,
            'teacher_id': self.teacher_town.id,
        })
        self.assertEqual(create_resp.status_code, 302)
        created_class = ClassGroup.objects.get(name='Grade 12 Physics', centre=self.town_branch)
        self.assertEqual(created_class.teacher, self.teacher_town)
        created_class.delete()
        
        # 2. Edit class as global admin
        response = self.admin_client.post(reverse('admin_edit_class', args=[self.class_town.id]), {
            'name': 'Grade 10 Edited',
            'centre_id': self.city_branch.id,
            'teacher_id': self.teacher_city.id,
            'description': 'This is an updated description'
        })
        self.assertEqual(response.status_code, 302)
        self.class_town.refresh_from_db()
        self.assertEqual(self.class_town.name, 'Grade 10 Edited')
        self.assertEqual(self.class_town.centre, self.city_branch)
        self.assertEqual(self.class_town.teacher, self.teacher_city)
        self.assertEqual(self.class_town.description, 'This is an updated description')
        
        # 3. Branch Admin isolation test:
        # Create a branch admin for Town Branch
        self.branch_admin = User.objects.create_user(username="branchadmin", password="branchpassword")
        UserProfile.objects.create(user=self.branch_admin, role="admin", centre=self.town_branch)
        
        self.branch_admin_client = Client()
        self.branch_admin_client.login(username="branchadmin", password="branchpassword")
        
        # Branch admin should not be able to edit class in City Branch
        response = self.branch_admin_client.post(reverse('admin_edit_class', args=[self.class_city.id]), {
            'name': 'Hacked Class Name',
            'centre_id': self.town_branch.id
        })
        self.assertEqual(response.status_code, 302) # Redirects to classes
        self.class_city.refresh_from_db()
        self.assertNotEqual(self.class_city.name, 'Hacked Class Name')
        
        # Branch admin should not be able to delete class in City Branch
        response = self.branch_admin_client.post(reverse('admin_delete_class', args=[self.class_city.id]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ClassGroup.objects.filter(id=self.class_city.id).exists())
        
        # 4. Delete class as global admin
        response = self.admin_client.post(reverse('admin_delete_class', args=[self.class_town.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ClassGroup.objects.filter(id=self.class_town.id).exists())


class SubjectSelectionTests(TestCase):
    def setUp(self):
        # Setup basic data
        self.centre = Centre.objects.create(name="Main Branch", code="MB")
        
        self.admin = User.objects.create_superuser(username="admin", password="adminpassword")
        self.admin_profile = UserProfile.objects.create(user=self.admin, role="admin", centre=self.centre)
        
        self.teacher = User.objects.create_user(username="teacher", password="teacherpassword")
        self.teacher_profile = UserProfile.objects.create(user=self.teacher, role="teacher", centre=self.centre)
        
        self.class_group = ClassGroup.objects.create(name="Class 10", centre=self.centre, teacher=self.teacher)
        self.subject = Subject.objects.create(name="Physics", class_group=self.class_group)
        self.student = Student.objects.create(student_id="STU101", first_name="Alice", last_name="Smith", class_group=self.class_group, pin="1234")
        
        self.admin_client = Client()
        self.admin_client.login(username="admin", password="adminpassword")
        
        self.teacher_client = Client()
        self.teacher_client.login(username="teacher", password="teacherpassword")

    def test_create_exam_with_subject(self):
        # Create exam with a subject
        response = self.admin_client.post(reverse('admin_exams'), {
            'name': 'Physics Midterm',
            'class_id': self.class_group.id,
            'subject_id': self.subject.id,
            'max_marks': '100',
            'passing_marks': '40',
            'date': '2026-05-20'
        })
        self.assertEqual(response.status_code, 302)
        
        # Verify exam is created and linked to Physics subject
        exam = Exam.objects.get(name="Physics Midterm")
        self.assertEqual(exam.subject, self.subject)
        self.assertEqual(exam.max_marks, 100)

    def test_edit_exam_subject(self):
        exam = Exam.objects.create(
            name="General Test",
            class_group=self.class_group,
            max_marks=100,
            passing_marks=40,
            date="2026-05-20"
        )
        self.assertIsNone(exam.subject)
        
        # Link it to Physics
        response = self.admin_client.post(reverse('admin_edit_exam', args=[exam.id]), {
            'name': 'Physics Test Updated',
            'class_id': self.class_group.id,
            'subject_id': self.subject.id,
            'max_marks': '100',
            'passing_marks': '40',
            'date': '2026-05-20'
        })
        self.assertEqual(response.status_code, 302)
        
        exam.refresh_from_db()
        self.assertEqual(exam.name, "Physics Test Updated")
        self.assertEqual(exam.subject, self.subject)

    def test_teacher_auto_selects_subject_in_enter_marks(self):
        exam = Exam.objects.create(
            name="Physics Final",
            class_group=self.class_group,
            subject=self.subject,
            max_marks=100,
            passing_marks=40,
            date="2026-05-20"
        )
        
        # Accessing enter_marks view without specifying subject_id in GET
        # The backend should automatically pre-select Physics because the exam has it linked
        response = self.teacher_client.get(reverse('enter_marks', args=[self.class_group.id]), {'exam_id': exam.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_subject'], self.subject)
        self.assertTrue(response.context['show_marks'])
        
        # Post marks for this exam and verify they save to the Physics subject
        response = self.teacher_client.post(reverse('enter_marks', args=[self.class_group.id]), {
            'exam_id': exam.id,
            # 'subject_id' is omitted, which tests if view automatically resolves it
            f'marks_{self.student.id}': '85'
        })
        self.assertEqual(response.status_code, 302)
        
        # Verify mark entry is correctly created with the correct subject
        mark = MarkEntry.objects.get(student=self.student, exam=exam)
        self.assertEqual(mark.subject, self.subject)
        self.assertEqual(mark.marks_obtained, 85)

    def test_today_attendance_status_on_parent_dashboard(self):
        # Establish parent dashboard session
        session = self.client.session
        session['logged_in_student'] = self.student.id
        session.save()
        
        # 1. No attendance today
        response = self.client.get(reverse('parent_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['today_status'])
        self.assertContains(response, "Not Marked")
        
        # 2. Mark student as present today
        today = timezone.now().date()
        Attendance.objects.create(student=self.student, date=today, status='present')
        
        response = self.client.get(reverse('parent_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['today_status'], 'present')
        self.assertContains(response, "Present")


class HomeTaskTests(TestCase):
    def setUp(self):
        # Setup test data
        self.centre = Centre.objects.create(name="Main Branch", code="MB")
        
        self.teacher = User.objects.create_user(username="teacher", password="teacherpassword")
        self.teacher_profile = UserProfile.objects.create(user=self.teacher, role="teacher", centre=self.centre)
        
        self.class_group = ClassGroup.objects.create(name="Class 10", centre=self.centre, teacher=self.teacher)
        self.subject = Subject.objects.create(name="Physics", class_group=self.class_group)
        self.student = Student.objects.create(student_id="STU101", first_name="Alice", last_name="Smith", class_group=self.class_group, pin="1234")
        
        self.teacher_client = Client()
        self.teacher_client.login(username="teacher", password="teacherpassword")
        
        # Parent Client setup
        self.parent_client = Client()
        session = self.parent_client.session
        session['logged_in_student'] = self.student.id
        session.save()

    def test_teacher_crud_home_task(self):
        # 1. View manage tasks page
        response = self.teacher_client.get(reverse('manage_tasks', args=[self.class_group.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Manage Home Tasks")
        
        # 2. Add Home Task
        today = timezone.now().date().strftime('%Y-%m-%d')
        response = self.teacher_client.post(reverse('manage_tasks', args=[self.class_group.id]), {
            'title': 'Solve Homework 1',
            'description': 'Solve problems 1-10 on page 42.',
            'subject_id': self.subject.id,
            'date': today
        })
        self.assertEqual(response.status_code, 302)
        
        # Verify it exists in DB
        task = HomeTask.objects.get(title="Solve Homework 1")
        self.assertEqual(task.description, "Solve problems 1-10 on page 42.")
        self.assertEqual(task.subject, self.subject)
        
        # 3. Delete Home Task
        response = self.teacher_client.post(reverse('delete_task', args=[task.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(HomeTask.objects.filter(title="Solve Homework 1").exists())

    def test_parent_dashboard_renders_tasks_in_malayalam(self):
        # 1. Parent dashboard shows empty state in Malayalam when no tasks today
        response = self.parent_client.get(reverse('parent_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ഇന്നത്തേക്ക് ഗൃഹപാഠങ്ങൾ ഒന്നും നൽകിയിട്ടില്ല.") # Empty state
        
        # 2. Create home task for today
        today = timezone.now().date()
        HomeTask.objects.create(
            title="Read Chapter 5",
            description="Read pages 50-60 of textbook.",
            class_group=self.class_group,
            subject=self.subject,
            date=today,
            created_by=self.teacher
        )
        
        # 3. View parent dashboard, verify task rendered in Malayalam
        response = self.parent_client.get(reverse('parent_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ഇന്നത്തെ ഗൃഹപാഠം")
        self.assertContains(response, "Read Chapter 5")
        self.assertContains(response, "Read pages 50-60 of textbook.")
        self.assertContains(response, "വിഷയം: Physics")


class WorkingDaysAccessTests(TestCase):
    def setUp(self):
        # 1. Superuser without profile
        self.superuser = User.objects.create_superuser(username="super", email="super@example.com", password="superpassword")
        
        # 2. Admin with profile
        self.centre = Centre.objects.create(name="Main Branch", code="MB")
        self.admin_user = User.objects.create_user(username="admin_user", password="adminpassword")
        self.admin_profile = UserProfile.objects.create(user=self.admin_user, role="admin", centre=self.centre)
        
        # 3. Non-admin user (teacher)
        self.teacher_user = User.objects.create_user(username="teacher_user", password="teacherpassword")
        self.teacher_profile = UserProfile.objects.create(user=self.teacher_user, role="teacher", centre=self.centre)

    def test_superuser_access_working_days(self):
        self.client.login(username="super", password="superpassword")
        response = self.client.get(reverse('admin_working_days'))
        self.assertEqual(response.status_code, 200)

    def test_admin_access_working_days(self):
        self.client.login(username="admin_user", password="adminpassword")
        response = self.client.get(reverse('admin_working_days'))
        self.assertEqual(response.status_code, 200)

    def test_non_admin_redirected(self):
        self.client.login(username="teacher_user", password="teacherpassword")
        response = self.client.get(reverse('admin_working_days'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('admin_login') + '?next=' + reverse('admin_working_days'))


class MultiCentreTeacherTests(TestCase):
    def setUp(self):
        self.town_branch = Centre.objects.create(name="Town Branch", code="TB")
        self.city_branch = Centre.objects.create(name="City Branch", code="CB")
        self.north_branch = Centre.objects.create(name="North Branch", code="NB")

        self.admin_user = User.objects.create_superuser(
            username="superadmin", email="admin@test.com", password="adminpassword"
        )
        UserProfile.objects.create(user=self.admin_user, role="admin", centre=None)

        self.class_town = ClassGroup.objects.create(name="Grade 10 Town", centre=self.town_branch)
        self.class_city = ClassGroup.objects.create(name="Grade 10 City", centre=self.city_branch)
        self.class_north = ClassGroup.objects.create(name="Grade 10 North", centre=self.north_branch)

        self.admin_client = Client()
        self.admin_client.login(username="superadmin", password="adminpassword")

    def test_add_and_edit_teacher_with_multiple_centres(self):
        # 1. Create teacher assigned to Town and City branches
        response = self.admin_client.post(reverse('admin_teachers'), {
            'username': 'multiteacher',
            'email': 'multi@test.com',
            'first_name': 'Multi',
            'last_name': 'Teacher',
            'password': 'password123',
            'centres_submitted': '1',
            'centre_ids': [self.town_branch.id, self.city_branch.id],
        })
        self.assertEqual(response.status_code, 302)

        teacher = User.objects.get(username='multiteacher')
        assigned_ids = set(teacher.profile.get_centres().values_list('id', flat=True))
        self.assertEqual(assigned_ids, {self.town_branch.id, self.city_branch.id})

        # 2. Teacher sees classes from both Town and City, but not North
        teacher_client = Client()
        teacher_client.login(username='multiteacher', password='password123')
        dash_resp = teacher_client.get(reverse('teacher_dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        class_ids = set(dash_resp.context['classes'].values_list('id', flat=True))
        self.assertEqual(class_ids, {self.class_town.id, self.class_city.id})

        # Allowed to access Town and City classes, blocked from North
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_town.id])).status_code, 200)
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_city.id])).status_code, 200)
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_north.id])).status_code, 404)

        # 3. Admin sees this teacher when filtering by either Town or City, not North
        self.admin_client.get(reverse('admin_switch_centre', args=[self.town_branch.id]))
        resp_town = self.admin_client.get(reverse('admin_teachers'))
        self.assertIn(teacher, list(resp_town.context['teachers']))

        self.admin_client.get(reverse('admin_switch_centre', args=[self.city_branch.id]))
        resp_city = self.admin_client.get(reverse('admin_teachers'))
        self.assertIn(teacher, list(resp_city.context['teachers']))

        self.admin_client.get(reverse('admin_switch_centre', args=[self.north_branch.id]))
        resp_north = self.admin_client.get(reverse('admin_teachers'))
        self.assertNotIn(teacher, list(resp_north.context['teachers']))

        # Reset filter to All Centres
        self.admin_client.get(reverse('admin_switch_centre', args=[0]))

        # 4. Edit teacher to switch centres from (Town, City) to (City, North)
        edit_get = self.admin_client.get(reverse('admin_edit_teacher', args=[teacher.id]))
        self.assertEqual(edit_get.status_code, 200)
        self.assertEqual(set(edit_get.context['teacher_centre_ids']), {self.town_branch.id, self.city_branch.id})

        edit_post = self.admin_client.post(reverse('admin_edit_teacher', args=[teacher.id]), {
            'first_name': 'Multi',
            'last_name': 'Updated',
            'email': 'multi@test.com',
            'centre_ids': [self.city_branch.id, self.north_branch.id],
        })
        self.assertEqual(edit_post.status_code, 302)

        teacher.refresh_from_db()
        teacher.profile.refresh_from_db()
        new_assigned_ids = set(teacher.profile.get_centres().values_list('id', flat=True))
        self.assertEqual(new_assigned_ids, {self.city_branch.id, self.north_branch.id})

        # Verify updated access: Town is now 404, North is now 200
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_town.id])).status_code, 404)
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_city.id])).status_code, 200)
        self.assertEqual(teacher_client.get(reverse('mark_attendance', args=[self.class_north.id])).status_code, 200)

    def test_add_and_edit_teacher_requires_at_least_one_centre(self):
        # Add teacher with centres_submitted=1 and no centre_ids should not create user
        resp = self.admin_client.post(reverse('admin_teachers'), {
            'username': 'nocentreteacher',
            'email': 'no@test.com',
            'first_name': 'No',
            'last_name': 'Centre',
            'password': 'password123',
            'centres_submitted': '1',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(User.objects.filter(username='nocentreteacher').exists())

        # Create valid teacher then try editing with empty centre_ids
        teacher = User.objects.create_user(username='validteacher', first_name='Valid', password='password123')
        profile = UserProfile.objects.create(user=teacher, role='teacher', centre=self.town_branch)
        profile.centres.add(self.town_branch)

        edit_resp = self.admin_client.post(reverse('admin_edit_teacher', args=[teacher.id]), {
            'first_name': 'Valid',
            'last_name': 'Still',
            'email': '',
        })
        self.assertEqual(edit_resp.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(set(profile.get_centres().values_list('id', flat=True)), {self.town_branch.id})


class TeacherAttendanceAndSalaryTests(TestCase):
    def setUp(self):
        from decimal import Decimal
        self.Decimal = Decimal
        self.town_branch = Centre.objects.create(name="Town Branch", code="TB")
        self.city_branch = Centre.objects.create(name="City Branch", code="CB")
        self.north_branch = Centre.objects.create(name="North Branch", code="NB")

        self.admin_user = User.objects.create_superuser(
            username="admin_att", email="admin@test.com", password="adminpassword"
        )
        UserProfile.objects.create(user=self.admin_user, role="admin", centre=None)

        self.teacher = User.objects.create_user(
            username="teacher_att", first_name="Asha", last_name="K", password="teacherpassword"
        )
        self.teacher_profile = UserProfile.objects.create(
            user=self.teacher, role="teacher", centre=self.town_branch, hourly_rate=Decimal('400.00')
        )
        self.teacher_profile.centres.set([self.town_branch, self.city_branch])

        self.class_town = ClassGroup.objects.create(name="Class 10", centre=self.town_branch, teacher=self.teacher)
        self.subject_phy = Subject.objects.create(name="Physics", class_group=self.class_town)

        self.admin_client = Client()
        self.admin_client.login(username="admin_att", password="adminpassword")

        self.teacher_client = Client()
        self.teacher_client.login(username="teacher_att", password="teacherpassword")

    def test_teacher_self_attendance_approval_and_salary_workflow(self):
        today = timezone.now().date()
        today_str = today.strftime('%Y-%m-%d')

        # 1. Teacher views self-attendance form and sees both assigned centres + assigned subject
        get_resp = self.teacher_client.get(reverse('teacher_self_attendance'))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Town Branch")
        self.assertContains(get_resp, "City Branch")
        self.assertContains(get_resp, "Physics")

        # 2. Teacher submits attendance with assigned subject (1.5 hours = 90 mins)
        post_resp = self.teacher_client.post(reverse('teacher_self_attendance'), {
            'centre_id': self.town_branch.id,
            'date': today_str,
            'time_in': '09:00',
            'time_out': '10:30',
            'subject_id': self.subject_phy.id,
            'portion': 'Chapter 1: Laws of Motion',
        })
        self.assertEqual(post_resp.status_code, 302)
        att1 = TeacherAttendance.objects.get(teacher=self.teacher, subject=self.subject_phy)
        self.assertEqual(att1.status, 'pending')
        self.assertEqual(att1.duration_minutes, 90)
        self.assertEqual(att1.duration_hours, self.Decimal('1.50'))

        # 3. Teacher submits another session at second centre with 'other' subject (2.0 hours)
        post_resp2 = self.teacher_client.post(reverse('teacher_self_attendance'), {
            'centre_id': self.city_branch.id,
            'date': today_str,
            'time_in': '14:00',
            'time_out': '16:00',
            'subject_id': 'other',
            'other_subject': 'Exam Revision',
            'portion': 'Mock paper discussion',
        })
        self.assertEqual(post_resp2.status_code, 302)
        att2 = TeacherAttendance.objects.get(teacher=self.teacher, other_subject='Exam Revision')
        self.assertEqual(att2.centre, self.city_branch)
        self.assertEqual(att2.status, 'pending')
        self.assertEqual(att2.duration_hours, self.Decimal('2.00'))

        # 4. Admin sees 2 pending entries, 0 approved, salary = 0.00 before approval
        admin_resp = self.admin_client.get(reverse('admin_teacher_attendance'), {
            'month': today.month, 'year': today.year
        })
        self.assertEqual(admin_resp.status_code, 200)
        self.assertEqual(admin_resp.context['pending_count'], 2)
        self.assertEqual(admin_resp.context['approved_count'], 0)
        self.assertEqual(admin_resp.context['grand_total_salary'], self.Decimal('0.00'))

        # 5. Admin approves att1 and att2 -> both move to approved list & salary = 3.50 * 400 = 1400.00
        self.admin_client.post(reverse('admin_approve_teacher_attendance', args=[att1.id]))
        self.admin_client.post(reverse('admin_approve_teacher_attendance', args=[att2.id]))
        att1.refresh_from_db()
        att2.refresh_from_db()
        self.assertEqual(att1.status, 'approved')
        self.assertEqual(att1.approved_by, self.admin_user)
        self.assertEqual(att2.status, 'approved')

        admin_resp_after = self.admin_client.get(reverse('admin_teacher_attendance'), {
            'month': today.month, 'year': today.year
        })
        self.assertEqual(admin_resp_after.context['pending_count'], 0)
        self.assertEqual(admin_resp_after.context['approved_count'], 2)
        self.assertEqual(admin_resp_after.context['grand_total_hours'], self.Decimal('3.50'))
        self.assertEqual(admin_resp_after.context['grand_total_salary'], self.Decimal('1400.00'))

        # 6. Admin updates hourly rate to 500 -> salary recalculates to 3.50 * 500 = 1750.00
        rate_resp = self.admin_client.post(reverse('admin_update_teacher_rate', args=[self.teacher.id]), {
            'hourly_rate': '500.00'
        })
        self.assertEqual(rate_resp.status_code, 302)
        self.teacher_profile.refresh_from_db()
        self.assertEqual(self.teacher_profile.hourly_rate, self.Decimal('500.00'))

        admin_resp_rate = self.admin_client.get(reverse('admin_teacher_attendance'), {
            'month': today.month, 'year': today.year
        })
        self.assertEqual(admin_resp_rate.context['grand_total_salary'], self.Decimal('1750.00'))

        # 7. Teacher cannot delete an already approved attendance entry
        self.teacher_client.post(reverse('teacher_delete_attendance', args=[att1.id]))
        self.assertTrue(TeacherAttendance.objects.filter(id=att1.id).exists())

    def test_teacher_attendance_validations_and_rejection(self):
        today_str = timezone.now().date().strftime('%Y-%m-%d')

        # Invalid time range (time_out <= time_in) should not save
        self.teacher_client.post(reverse('teacher_self_attendance'), {
            'centre_id': self.town_branch.id,
            'date': today_str,
            'time_in': '11:00',
            'time_out': '10:00',
            'subject_id': self.subject_phy.id,
            'portion': 'Invalid time test',
        })
        self.assertEqual(TeacherAttendance.objects.count(), 0)

        # Unassigned centre should not save
        self.teacher_client.post(reverse('teacher_self_attendance'), {
            'centre_id': self.north_branch.id,
            'date': today_str,
            'time_in': '09:00',
            'time_out': '10:00',
            'subject_id': self.subject_phy.id,
            'portion': 'Unassigned centre test',
        })
        self.assertEqual(TeacherAttendance.objects.count(), 0)

        # Valid submission, then admin rejects with remarks
        self.teacher_client.post(reverse('teacher_self_attendance'), {
            'centre_id': self.town_branch.id,
            'date': today_str,
            'time_in': '09:00',
            'time_out': '10:00',
            'subject_id': self.subject_phy.id,
            'portion': 'Rejected entry test',
        })
        entry = TeacherAttendance.objects.get(teacher=self.teacher)
        self.admin_client.post(reverse('admin_reject_teacher_attendance', args=[entry.id]), {
            'admin_remarks': 'Duplicate entry'
        })
        entry.refresh_from_db()
        self.assertEqual(entry.status, 'rejected')
        self.assertEqual(entry.admin_remarks, 'Duplicate entry')

    def test_varying_hourly_salaries_via_add_and_edit_teacher_forms(self):
        today = timezone.now().date()

        # Add Teacher A with hourly_rate = 350 and Teacher B with hourly_rate = 600
        self.admin_client.post(reverse('admin_teachers'), {
            'username': 'teacher_a',
            'email': 'a@test.com',
            'first_name': 'Teacher',
            'last_name': 'A',
            'password': 'password123',
            'hourly_rate': '350',
            'centres_submitted': '1',
            'centre_ids': [self.town_branch.id],
        })
        self.admin_client.post(reverse('admin_teachers'), {
            'username': 'teacher_b',
            'email': 'b@test.com',
            'first_name': 'Teacher',
            'last_name': 'B',
            'password': 'password123',
            'hourly_rate': '600',
            'centres_submitted': '1',
            'centre_ids': [self.town_branch.id],
        })

        t_a = User.objects.get(username='teacher_a')
        t_b = User.objects.get(username='teacher_b')
        self.assertEqual(t_a.profile.hourly_rate, self.Decimal('350.00'))
        self.assertEqual(t_b.profile.hourly_rate, self.Decimal('600.00'))

        # Edit Teacher A's hourly salary to 450 via Edit Teacher form
        self.admin_client.post(reverse('admin_edit_teacher', args=[t_a.id]), {
            'first_name': 'Teacher',
            'last_name': 'A',
            'email': 'a@test.com',
            'hourly_rate': '450',
            'centre_ids': [self.town_branch.id],
        })
        t_a.profile.refresh_from_db()
        self.assertEqual(t_a.profile.hourly_rate, self.Decimal('450.00'))

        # Create approved 2-hour sessions for both teachers
        from datetime import time
        TeacherAttendance.objects.create(
            teacher=t_a, centre=self.town_branch, date=today,
            time_in=time(9, 0), time_out=time(11, 0),
            other_subject='Maths', portion='Algebra', status='approved',
            approved_by=self.admin_user, approved_at=timezone.now()
        )
        TeacherAttendance.objects.create(
            teacher=t_b, centre=self.town_branch, date=today,
            time_in=time(11, 0), time_out=time(13, 0),
            other_subject='Science', portion='Optics', status='approved',
            approved_by=self.admin_user, approved_at=timezone.now()
        )

        resp = self.admin_client.get(reverse('admin_teacher_attendance'), {
            'month': today.month, 'year': today.year, 'tab': 'salary'
        })
        rows_by_username = {r['teacher'].username: r for r in resp.context['salary_rows']}
        # Teacher A: 2 hrs * 450 = 900.00; Teacher B: 2 hrs * 600 = 1200.00
        self.assertEqual(rows_by_username['teacher_a']['salary'], self.Decimal('900.00'))
        self.assertEqual(rows_by_username['teacher_b']['salary'], self.Decimal('1200.00'))
        self.assertEqual(resp.context['grand_total_salary'], self.Decimal('2100.00'))


class SubjectAndTeacherAssignmentTests(TestCase):
    def setUp(self):
        self.town_branch = Centre.objects.create(name="Town Branch", code="TB")
        self.admin_user = User.objects.create_superuser(
            username="subj_admin", email="admin@test.com", password="adminpassword"
        )
        UserProfile.objects.create(user=self.admin_user, role="admin", centre=None)

        self.teacher1 = User.objects.create_user(username="t_one", first_name="One", password="password123")
        p1 = UserProfile.objects.create(user=self.teacher1, role="teacher", centre=self.town_branch)
        p1.centres.add(self.town_branch)

        self.teacher2 = User.objects.create_user(username="t_two", first_name="Two", password="password123")
        p2 = UserProfile.objects.create(user=self.teacher2, role="teacher", centre=self.town_branch)
        p2.centres.add(self.town_branch)

        self.class10 = ClassGroup.objects.create(name="Class 10", centre=self.town_branch)
        self.class9 = ClassGroup.objects.create(name="Class 9", centre=self.town_branch)

        self.admin_client = Client()
        self.admin_client.login(username="subj_admin", password="adminpassword")

    def test_subject_crud_with_teacher_assignment(self):
        # 1. Create subject via top-level Manage Subjects page with assigned teacher1
        resp = self.admin_client.post(reverse('admin_all_subjects'), {
            'class_id': self.class10.id,
            'name': 'Chemistry',
            'teacher_ids': [self.teacher1.id],
        })
        self.assertEqual(resp.status_code, 302)
        chem = Subject.objects.get(name='Chemistry', class_group=self.class10)
        self.assertEqual(set(chem.teachers.values_list('id', flat=True)), {self.teacher1.id})

        # 2. Create subject via per-class subjects page with both teachers
        resp2 = self.admin_client.post(reverse('admin_subjects', args=[self.class10.id]), {
            'name': 'Biology',
            'teacher_ids': [self.teacher1.id, self.teacher2.id],
        })
        self.assertEqual(resp2.status_code, 302)
        bio = Subject.objects.get(name='Biology', class_group=self.class10)
        self.assertEqual(set(bio.teachers.values_list('id', flat=True)), {self.teacher1.id, self.teacher2.id})

        # 3. Edit Chemistry: rename, move to Class 9, reassign to teacher2 only
        edit_resp = self.admin_client.post(reverse('admin_edit_subject', args=[chem.id]), {
            'name': 'Organic Chemistry',
            'class_id': self.class9.id,
            'teachers_submitted': '1',
            'teacher_ids': [self.teacher2.id],
            'next': reverse('admin_all_subjects'),
        })
        self.assertEqual(edit_resp.status_code, 302)
        chem.refresh_from_db()
        self.assertEqual(chem.name, 'Organic Chemistry')
        self.assertEqual(chem.class_group, self.class9)
        self.assertEqual(set(chem.teachers.values_list('id', flat=True)), {self.teacher2.id})

        # 4. Delete Biology
        del_resp = self.admin_client.post(reverse('admin_delete_subject', args=[bio.id]), {
            'next': reverse('admin_all_subjects'),
        })
        self.assertEqual(del_resp.status_code, 302)
        self.assertFalse(Subject.objects.filter(id=bio.id).exists())

    def test_add_and_edit_teacher_with_multiple_subjects(self):
        s_math = Subject.objects.create(name='Maths', class_group=self.class10)
        s_phy = Subject.objects.create(name='Physics', class_group=self.class10)
        s_eng = Subject.objects.create(name='English', class_group=self.class9)

        # 1. Add teacher selecting multiple subjects (Maths, Physics)
        resp = self.admin_client.post(reverse('admin_teachers'), {
            'username': 'multi_subj_teacher',
            'email': 'ms@test.com',
            'first_name': 'Multi',
            'last_name': 'Subj',
            'password': 'password123',
            'centres_submitted': '1',
            'centre_ids': [self.town_branch.id],
            'subject_ids': [s_math.id, s_phy.id],
        })
        self.assertEqual(resp.status_code, 302)
        teacher = User.objects.get(username='multi_subj_teacher')
        self.assertEqual(set(teacher.assigned_subjects.values_list('id', flat=True)), {s_math.id, s_phy.id})

        # Verify teacher self-attendance dropdown shows their assigned subjects (Maths, Physics) and NOT English
        t_client = Client()
        t_client.login(username='multi_subj_teacher', password='password123')
        att_get = t_client.get(reverse('teacher_self_attendance'))
        self.assertEqual(set(att_get.context['assigned_subjects'].values_list('id', flat=True)), {s_math.id, s_phy.id})

        # 2. Edit teacher to switch subjects to (Physics, English)
        edit_resp = self.admin_client.post(reverse('admin_edit_teacher', args=[teacher.id]), {
            'first_name': 'Multi',
            'last_name': 'Subj',
            'email': 'ms@test.com',
            'centre_ids': [self.town_branch.id],
            'subjects_submitted': '1',
            'subject_ids': [s_phy.id, s_eng.id],
        })
        self.assertEqual(edit_resp.status_code, 302)
        self.assertEqual(set(teacher.assigned_subjects.values_list('id', flat=True)), {s_phy.id, s_eng.id})
        self.assertIn(teacher, s_eng.teachers.all())
        self.assertNotIn(teacher, s_math.teachers.all())


class AdminFeeManagementTests(TestCase):
    def setUp(self):
        from decimal import Decimal
        self.Decimal = Decimal
        self.town_branch = Centre.objects.create(name="Town Branch", code="TB")
        self.city_branch = Centre.objects.create(name="City Branch", code="CB")

        self.admin_user = User.objects.create_superuser(
            username="fee_admin", email="fee@test.com", password="adminpassword"
        )
        UserProfile.objects.create(user=self.admin_user, role="admin", centre=None)

        self.class_town = ClassGroup.objects.create(name="Class 10", centre=self.town_branch)
        self.class_city = ClassGroup.objects.create(name="Class 9", centre=self.city_branch)

        self.s1 = Student.objects.create(student_id="F001", first_name="Aarav", last_name="M", class_group=self.class_town, pin="1111")
        self.s2 = Student.objects.create(student_id="F002", first_name="Diya", last_name="N", class_group=self.class_town, pin="2222")
        self.s3 = Student.objects.create(student_id="F003", first_name="Rohan", last_name="V", class_group=self.class_city, pin="3333")

        # s1: Fixed 2000, Paid 2000 -> Pending 0 (Paid)
        StudentFee.objects.create(student=self.s1, month=12, year=2026, amount=Decimal('2000.00'))
        FeePayment.objects.create(student=self.s1, month=12, year=2026, amount_paid=Decimal('2000.00'))

        # s2: Fixed 2000, Paid 500 -> Pending 1500 (Partial)
        StudentFee.objects.create(student=self.s2, month=12, year=2026, amount=Decimal('2000.00'))
        FeePayment.objects.create(student=self.s2, month=12, year=2026, amount_paid=Decimal('500.00'))

        # s3: Fixed 1500, Paid 0 -> Pending 1500 (Pending)
        StudentFee.objects.create(student=self.s3, month=12, year=2026, amount=Decimal('1500.00'))

        self.admin_client = Client()
        self.admin_client.login(username="fee_admin", password="adminpassword")

    def test_admin_fees_overview_and_filters(self):
        # 1. All students overview (grouped into 2 separate centre sections)
        resp = self.admin_client.get(reverse('admin_fees'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['total_students_count'], 3)
        self.assertEqual(len(resp.context['centre_fee_groups']), 2)
        groups_by_name = {g['centre_name']: g for g in resp.context['centre_fee_groups']}
        self.assertEqual(groups_by_name['Town Branch']['total_fixed'], self.Decimal('4000.00'))
        self.assertEqual(groups_by_name['Town Branch']['total_paid'], self.Decimal('2500.00'))
        self.assertEqual(groups_by_name['Town Branch']['total_pending'], self.Decimal('1500.00'))
        self.assertEqual(groups_by_name['City Branch']['total_fixed'], self.Decimal('1500.00'))
        self.assertEqual(groups_by_name['City Branch']['total_paid'], self.Decimal('0.00'))
        self.assertEqual(groups_by_name['City Branch']['total_pending'], self.Decimal('1500.00'))

        self.assertEqual(resp.context['grand_total_fixed'], self.Decimal('5500.00'))
        self.assertEqual(resp.context['grand_total_paid'], self.Decimal('2500.00'))
        self.assertEqual(resp.context['grand_total_pending'], self.Decimal('3000.00'))

        # 1b. Filter by centre_id query parameter directly
        resp_city_param = self.admin_client.get(reverse('admin_fees'), {'centre_id': self.city_branch.id})
        self.assertEqual(len(resp_city_param.context['centre_fee_groups']), 1)
        self.assertEqual(resp_city_param.context['centre_fee_groups'][0]['centre_name'], 'City Branch')

        rows = {r['student'].student_id: r for r in resp.context['student_fee_rows']}
        self.assertEqual(rows['F001']['status'], 'paid')
        self.assertEqual(rows['F001']['pending_fee'], self.Decimal('0.00'))
        self.assertEqual(rows['F002']['status'], 'partial')
        self.assertEqual(rows['F002']['pending_fee'], self.Decimal('1500.00'))
        self.assertEqual(rows['F003']['status'], 'pending')
        self.assertEqual(rows['F003']['pending_fee'], self.Decimal('1500.00'))

        # 2. Filter by pending only
        resp_pending = self.admin_client.get(reverse('admin_fees'), {'status': 'pending'})
        self.assertEqual(resp_pending.context['total_students_count'], 2)
        self.assertEqual(resp_pending.context['grand_total_pending'], self.Decimal('3000.00'))

        # 3. Filter by paid only
        resp_paid = self.admin_client.get(reverse('admin_fees'), {'status': 'paid'})
        self.assertEqual(resp_paid.context['total_students_count'], 1)
        self.assertEqual(resp_paid.context['student_fee_rows'][0]['student'], self.s1)

        # 4. Filter by active centre (Town Branch -> F001 and F002 only)
        self.admin_client.get(reverse('admin_switch_centre', args=[self.town_branch.id]))
        resp_town = self.admin_client.get(reverse('admin_fees'))
        self.assertEqual(resp_town.context['total_students_count'], 2)
        self.assertEqual(resp_town.context['grand_total_fixed'], self.Decimal('4000.00'))
        self.assertEqual(resp_town.context['grand_total_paid'], self.Decimal('2500.00'))
        self.assertEqual(resp_town.context['grand_total_pending'], self.Decimal('1500.00'))

    def test_admin_fees_export_excel(self):
        import io
        import openpyxl

        # 1. Export all centres -> creates 'All Centres' + separate tab for each centre
        resp = self.admin_client.get(reverse('admin_fees_export_excel'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        self.assertIn('.xlsx', resp['Content-Disposition'])

        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertIn('All Centres', wb.sheetnames)
        self.assertIn('Town Branch', wb.sheetnames)
        self.assertIn('City Branch', wb.sheetnames)

        # Verify Town Branch sheet contains F001 and F002
        town_ws = wb['Town Branch']
        student_ids = [town_ws.cell(row=r, column=1).value for r in range(3, town_ws.max_row + 1)]
        self.assertIn('F001', student_ids)
        self.assertIn('F002', student_ids)
        self.assertNotIn('F003', student_ids)

        # 2. Export filtered to City Branch + search query
        resp_city = self.admin_client.get(reverse('admin_fees_export_excel'), {
            'centre_id': self.city_branch.id,
            'q': 'Rohan',
        })
        self.assertEqual(resp_city.status_code, 200)
        wb_city = openpyxl.load_workbook(io.BytesIO(resp_city.content))
        self.assertEqual(wb_city.sheetnames, ['City Branch'])
        city_ws = wb_city['City Branch']
        self.assertEqual(city_ws.cell(row=3, column=1).value, 'F003')
        self.assertEqual(city_ws.cell(row=3, column=7).value, 1500.0)








