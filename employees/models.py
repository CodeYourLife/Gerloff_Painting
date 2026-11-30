from django.db import models
from django.contrib.auth.models import User
from datetime import date
from accounts.identity_email import UniqueIdentityEmailMixin


class TemporaryPassword(models.Model):
    id = models.BigAutoField(primary_key=True)
    expiration = models.DateTimeField()
    password = models.CharField(max_length=2000, null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    is_active = models.BooleanField(default=True)


class LoginAttempt(models.Model):
    RESULT_SUCCESS = "success"
    RESULT_FAILED = "failed"

    FAILURE_USERNAME_NOT_FOUND = "username_not_found"
    FAILURE_PASSWORD_INCORRECT = "password_incorrect"
    FAILURE_INACTIVE_USER = "inactive_user"

    username = models.CharField(max_length=150, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    result = models.CharField(max_length=20)
    failure_reason = models.CharField(max_length=100, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    attempted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-attempted_at", "-id"]

    def __str__(self):
        return f"{self.attempted_at} {self.username} {self.result}"


class Employers(models.Model):
    id = models.BigAutoField(primary_key=True)
    company_name = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.company_name}"


class EmployeeTitles(models.Model): #Warehouse, Office, Estimator, Superintendent, Painter
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=50)

    def __str__(self):
        return f"{self.description}"


class EmployeeLevels(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=50)
    pay_rate = models.DecimalField(
        max_digits=6, decimal_places=2, blank=True, null=True)

    def __str__(self):
        return f"{self.description}"


class GPUserAccount(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    pinEntryDate = models.DateTimeField(blank=False, auto_now_add=True)
    pin = models.IntegerField(blank=False, unique=True)


class Employees(UniqueIdentityEmailMixin, models.Model):
    id = models.BigAutoField(primary_key=True)
    employee_number = models.IntegerField(default=0)
    active = models.BooleanField(default=True)
    first_name = models.CharField(null=True, max_length=50)
    middle_name = models.CharField(null=True, blank=True, max_length=50)
    last_name = models.CharField(null=True, max_length=50)
    phone = models.CharField(null=True, max_length=50, blank=True)
    email = models.EmailField(null=True, blank=True)
    level = models.ForeignKey(
        EmployeeLevels, on_delete=models.PROTECT, null=True, blank=True)
    nickname = models.CharField(null=True, max_length=50, blank=True)
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, null=True, blank=True)
    job_title = models.ForeignKey(EmployeeTitles, on_delete=models.CASCADE, null=True)
    employer = models.CharField(max_length=100)  # dont use, use employment_company instead
    pin = models.IntegerField(null=True, blank=True)
    date_added = models.DateField(null=False, blank=False)
    birth_date = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=[("Male", "Male"), ("Female", "Female"),("Unassigned", "Unassigned"),("Select", "Select")], default="Select")
    height = models.CharField(max_length=100,null=True, blank=True)
    weight = models.CharField(max_length=100, null=True, blank=True)
    employment_company = models.ForeignKey(Employers, on_delete=models.CASCADE, null=True)
    vacation_days_per_year = models.IntegerField(null=True, blank=True)


    def __str__(self):
        return f"{self.first_name} {self.last_name}"

    def toolbox_talk_summary(self):
        from datetime import date
        from django.db.models import Q
        from employees.models import ScheduledToolboxTalks, CompletedToolboxTalks

        completed_talks = []
        incomplete_talks = []

        if (
                not self.job_title or
                self.job_title.description not in [
            "Painter",
            "Warehouse",
            "Superintendent"
        ]
        ):
            return {
                "completed_count": 0,
                "incomplete_count": 0,
                "completed_talks": completed_talks,
                "incomplete_talks": incomplete_talks,
            }

        scheduled_qs = ScheduledToolboxTalks.objects.filter(
            date__lte=date.today(),
            date__gte=self.date_added
        ).filter(
            Q(is_all_employees=True) |
            Q(scheduledtoolboxtalkemployees__employee=self)
        ).distinct().order_by("-date")

        for talk in scheduled_qs:
            completed = CompletedToolboxTalks.objects.filter(
                employee=self,
                master=talk,
                is_excused=False
            ).order_by("-date").first()
            is_excused = CompletedToolboxTalks.objects.filter(
                employee=self,
                master=talk,
                is_excused=True
            ).exists()

            if is_excused:
                continue

            description = talk.master.description if talk.master else (talk.description or "Custom Toolbox Talk")

            row = {
                "talk": talk,
                "description": description,
                "scheduled_date": talk.date,
                "completed_date": completed.date if completed else None,
                "is_all_employees": talk.is_all_employees,
                "notes": talk.notes or "",
            }

            if completed:
                completed_talks.append(row)
            else:
                incomplete_talks.append(row)

        return {
            "completed_count": len(completed_talks),
            "incomplete_count": len(incomplete_talks),
            "completed_talks": completed_talks,
            "incomplete_talks": incomplete_talks,
        }

    def certification_summary(self):
        certifications = Certifications.objects.filter(
            employee=self
        ).select_related(
            "category",
            "category__template",
            "job"
        ).order_by(
            "is_closed",
            "date_expires",
            "category__description"
        )

        open_certifications = certifications.filter(is_closed=False)
        closed_certifications = certifications.filter(is_closed=True)

        return {
            "count": open_certifications.count(),
            "open_count": open_certifications.count(),
            "closed_count": closed_certifications.count(),
            "open_certifications": open_certifications,
            "closed_certifications": closed_certifications,
        }

    def inventory_summary(self):
        from equipment.models import Inventory
        assigned_inventory = Inventory.objects.filter(
            assigned_to=self,
            is_closed=False
        ).select_related(
            "inventory_type",
            "job_number"
        ).order_by(
            "inventory_type__type",
            "number",
            "item"
        )

        return {
            "count": assigned_inventory.count(),
            "assigned_inventory": assigned_inventory,
        }


class PMTasks(models.Model):
    id = models.BigAutoField(primary_key=True)
    date_added = models.DateField(default=date.today)
    date_started = models.DateField(null=True, blank=True)
    date_completed = models.DateField(null=True, blank=True)
    assigned_employee = models.ForeignKey(
        Employees,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pm_tasks_assigned",
    )
    description = models.CharField(max_length=2000)
    job = models.ForeignKey(
        "jobs.Jobs",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pm_tasks",
    )
    due_date = models.DateField(null=True, blank=True)
    is_work_order = models.BooleanField(default=False)
    is_start_date = models.BooleanField(default=False)
    added_by = models.ForeignKey(
        Employees,
        on_delete=models.PROTECT,
        related_name="pm_tasks_added",
    )

    class Meta:
        ordering = ("date_completed", "due_date", "id")

    def __str__(self):
        return self.description


class PMTaskNotes(models.Model):
    id = models.BigAutoField(primary_key=True)
    task = models.ForeignKey(
        PMTasks,
        on_delete=models.CASCADE,
        related_name="notes",
    )
    employee = models.ForeignKey(
        Employees,
        on_delete=models.PROTECT,
        related_name="pm_task_notes",
    )
    date = models.DateField(default=date.today)
    description = models.CharField(max_length=2000)

    class Meta:
        ordering = ("-date", "-id")

class EmployeeJob(models.Model):
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

class Metrics(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=1000)  # Brush/Roll, Spray

    def __str__(self):
        return f"{self.description}"

    def total_numbers(self):
        totalnumbers = -1
        for x in MetricCategories.objects.filter(metric=self):
            totalnumbers = totalnumbers + 1
        return totalnumbers


class MetricAssessment(models.Model):
    id = models.BigAutoField(primary_key=True)
    reviewer = models.ForeignKey(Employees, on_delete=models.PROTECT)
    date = models.DateField()
    note = models.CharField(max_length=2000, blank=True, null=True)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

    def __str__(self):
        return f"{self.date} {self.reviewer}"


class DailyReports(models.Model):
    id = models.BigAutoField(primary_key=True)
    foreman = models.ForeignKey(Employees, on_delete=models.PROTECT)
    date = models.DateField()
    note = models.CharField(max_length=2000, null=True, blank=True)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

    def __str__(self):
        return f"{self.foreman} {self.date}"


class EmployeeReview(models.Model):
    id = models.BigAutoField(primary_key=True)
    assessment = models.ForeignKey(
        MetricAssessment, on_delete=models.PROTECT, null=True, blank=True)
    daily_report = models.ForeignKey(
        DailyReports, on_delete=models.PROTECT, null=True, blank=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)

    def __str__(self):
        if self.assessment != None:
            return f"{self.assessment} {self.employee}"
        else:
            return f"{self.daily_report} {self.employee}"


class TrainingTopic(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=2000)  # spray training
    details = models.CharField(max_length=2000)  # class syllabus / outline
    assessment_category = models.ForeignKey(
        Metrics, on_delete=models.PROTECT, related_name="class1", null=True, blank=True)
    assessment_category1 = models.ForeignKey(
        Metrics, on_delete=models.PROTECT, related_name="class2", null=True, blank=True)

    def __str__(self):
        return f"{self.description}"


class ClassOccurrence(models.Model):
    id = models.BigAutoField(primary_key=True)
    topic = models.ForeignKey(
        TrainingTopic, on_delete=models.PROTECT, null=True, blank=True)
    description = models.CharField(max_length=500)
    date = models.DateField()
    teacher = models.ForeignKey(
        Employees, on_delete=models.PROTECT, null=True, blank=True)
    teacher2 = models.CharField(max_length=100, null=True, blank=True)
    note = models.CharField(max_length=2000, null=True, blank=True)
    location = models.CharField(max_length=100, null=True, blank=True)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

    def __str__(self):
        return f"{self.description} {self.date}"


class ClassAttendees(models.Model):
    id = models.BigAutoField(primary_key=True)
    class_event = models.ForeignKey(ClassOccurrence, on_delete=models.PROTECT)
    student = models.ForeignKey(
        Employees, on_delete=models.PROTECT, null=True, blank=True)
    student2 = models.CharField(max_length=100, null=True, blank=True)
    note = models.CharField(max_length=2000, null=True, blank=True)


class Exam(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=500)  # spray exam
    details = models.CharField(max_length=2000)  # spray exam
    max_score = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.description}"


class ExamScore(models.Model):
    id = models.BigAutoField(primary_key=True)
    exam = models.ForeignKey(
        Exam, on_delete=models.PROTECT, null=True, blank=True)
    exam2 = models.CharField(max_length=200, null=True, blank=True)
    student = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="student", null=True, blank=True)
    student2 = models.CharField(max_length=100, null=True, blank=True)
    teacher = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="teacher", null=True, blank=True)
    teacher2 = models.CharField(max_length=100, null=True, blank=True)
    score = models.IntegerField(default=0, null=True, blank=True)
    custom_score_max = models.IntegerField(default=0, null=True, blank=True)
    note = models.CharField(max_length=2000, null=True, blank=True)
    date = models.DateField(blank=True, null=True)

    def __str__(self):
        return f"{self.student} {self.exam} {self.date}"


class SuperWeeklyReport(models.Model):
    id = models.BigAutoField(primary_key=True)
    date = models.DateField()
    job = models.ForeignKey('jobs.Jobs', on_delete=models.PROTECT)
    superintendent = models.ForeignKey(Employees, on_delete=models.PROTECT)
    total_weekly_hours = models.DecimalField(
        max_digits=6, decimal_places=2, blank=True, null=True)
    completed = models.CharField(max_length=2000)
    remaining = models.CharField(max_length=2000)
    issues = models.CharField(max_length=2000)


class SuperReportEmployees(models.Model):
    id = models.BigAutoField(primary_key=True)
    report = models.ForeignKey(SuperWeeklyReport, on_delete=models.PROTECT)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)


class Mentorship(models.Model):
    id = models.BigAutoField(primary_key=True)
    apprentice = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="apprentice")
    mentor = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="mentor")
    start_date = models.DateField()
    note = models.CharField(max_length=2000, null=True, blank=True)
    is_closed = models.BooleanField(default=False)
    end_date = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.mentor} {self.apprentice}"


class MentorshipNotes(models.Model):
    id = models.BigAutoField(primary_key=True)
    mentorship = models.ForeignKey(Mentorship, on_delete=models.PROTECT)
    date = models.DateField()
    user = models.ForeignKey(Employees, on_delete=models.PROTECT)
    note = models.CharField(null=True, max_length=2000)


class CertificationCategories(models.Model):
    id = models.BigAutoField(primary_key=True)
    # OSHA30, dbids card, tuburculosis, CRMC, Respirator Clearance
    description = models.CharField(null=True, max_length=200)
    template = models.ForeignKey(
        'CategoryTemplates',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="categories",
    )
    expiration_days = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.description}"


class CategoryTemplates(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=200)

    def __str__(self):
        return f"{self.name}"


class CategoryTemplateFields(models.Model):
    TEXT_FIELD = "text"
    YES_NO_FIELD = "yes_no"
    FIELD_TYPE_CHOICES = [
        (TEXT_FIELD, "Text"),
        (YES_NO_FIELD, "Yes / No"),
    ]

    id = models.BigAutoField(primary_key=True)
    template = models.ForeignKey(CategoryTemplates, on_delete=models.PROTECT, related_name="fields")
    custom_attribute = models.CharField(max_length=200)
    field_type = models.CharField(max_length=50, choices=FIELD_TYPE_CHOICES, default=TEXT_FIELD)

    def __str__(self):
        return f"{self.template} - {self.custom_attribute}"


class Certifications(models.Model):
    id = models.BigAutoField(primary_key=True)
    category = models.ForeignKey(
        CertificationCategories, on_delete=models.PROTECT, null=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT, null=True, blank=True)
    subcontractor = models.ForeignKey(
        'subcontractors.Subcontractors',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    subcontractor_employee = models.ForeignKey(
        'subcontractors.Subcontractor_Employees',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    subcontractor_employee_name = models.CharField(null=True, blank=True, max_length=250)
    description = models.CharField(null=True, blank=True, max_length=500)
    date_received = models.DateField(null=True, blank=True)
    date_expires = models.DateField(null=True, blank=True)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)
    note = models.CharField(null=True, blank=True, max_length=2000)
    is_flagged_when_expired = models.BooleanField(default=True)
    is_closed = models.BooleanField(default=False)
    action_required = models.BooleanField(default=False)
    action = models.CharField(null=True, blank=True, max_length=500)

    @property
    def owner_display(self):
        if self.employee:
            return str(self.employee)
        if self.subcontractor:
            if self.subcontractor_employee:
                employee_name = self.subcontractor_employee.name
            else:
                employee_name = self.subcontractor_employee_name
            if employee_name:
                return f"{self.subcontractor.company} - {employee_name}"
            return str(self.subcontractor)
        return "Unassigned"

    def __str__(self):
        return f"{self.category} {self.owner_display}"


class CertificationCustomAttributes(models.Model):
    id = models.BigAutoField(primary_key=True)
    category = models.ForeignKey(CertificationCategories, on_delete=models.PROTECT, null=True)
    certification = models.ForeignKey(Certifications, on_delete=models.PROTECT, null=True)
    template_field = models.ForeignKey(CategoryTemplateFields, on_delete=models.PROTECT, null=True, blank=True)
    custom_attribute = models.CharField(max_length=200)
    field_type = models.CharField(
        max_length=50,
        choices=CategoryTemplateFields.FIELD_TYPE_CHOICES,
        default=CategoryTemplateFields.TEXT_FIELD,
    )
    custom_attribute_result = models.CharField(max_length=200)

class CertificationNotes(models.Model):
    id = models.BigAutoField(primary_key=True)
    certification = models.ForeignKey(
        Certifications, on_delete=models.PROTECT, null=True)
    date = models.DateField()
    user = models.ForeignKey(Employees, on_delete=models.PROTECT)
    note = models.CharField(null=True, max_length=2000)


class EmployeePendingActions(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT, null=True, blank=True)
    subcontractor_employee = models.ForeignKey(
        'subcontractors.Subcontractor_Employees',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    certification = models.ForeignKey(
        Certifications, on_delete=models.PROTECT, null=True, blank=True)
    date = models.DateField(null=True, blank=True)
    description = models.CharField(max_length=500)
    notes = models.CharField(null=True, blank=True, max_length=2000)
    is_complete = models.BooleanField(default=False)
    confirmed_is_complete = models.BooleanField(default=False)

    @property
    def assignee_display(self):
        if self.employee:
            return str(self.employee)
        if self.subcontractor_employee:
            return f"[SUB] {self.subcontractor_employee}"
        return "Unassigned"

    def __str__(self):
        return f"{self.assignee_display} {self.description}"


class CertificationActionRequired(models.Model):
    id = models.BigAutoField(primary_key=True)
    action = models.CharField(null=True, max_length=200)
    main = models.ForeignKey(Certifications, on_delete=models.PROTECT)

    def __str__(self):
        return f"{self.action}"


class WriteUp(models.Model):
    id = models.BigAutoField(primary_key=True)
    supervisor = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="Supervisor")
    employee = models.ForeignKey(
        Employees, on_delete=models.PROTECT, related_name="Employee")
    date = models.DateField()
    description = models.CharField(max_length=100)
    note = models.CharField(max_length=2000, null=True, blank=True)
    job = models.ForeignKey(
        'jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

    def __str__(self):
        return f"{self.date} {self.employee} {self.description}"


class WriteUpDefaults(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.description}"


class Vacation(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    vacation_date = models.DateField()
    duration = models.IntegerField(default=0)
    employee_note = models.CharField(max_length=2000)
    is_approved = models.BooleanField(default=False)
    is_rejected = models.BooleanField(default=False)
    request_date = models.DateField()
    first_day = models.DateField()
    last_day = models.DateField()
    is_cancelled = models.BooleanField(default=False)
    cancellation_requested = models.BooleanField(default=False)
    cancelled_date = models.DateField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        Employees,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vacations_cancelled",
    )


class VacationDefaults(models.Model):
    id = models.BigAutoField(primary_key=True)
    painter_days_per_year = models.IntegerField(default=0)
    non_painter_days_per_year = models.IntegerField(default=0)

    def __str__(self):
        return "Vacation Defaults"


class VacationNotes(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT, related_name="vacation_notes")
    user = models.ForeignKey(Employees, on_delete=models.PROTECT, related_name="vacation_notes_written")
    date = models.DateField()
    note = models.CharField(max_length=2000)

    def __str__(self):
        return f"{self.date} {self.employee} {self.note}"


class VacationApprovers(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)


class ApprovedVacations(models.Model):
    id = models.BigAutoField(primary_key=True)
    request = models.ForeignKey(Vacation, on_delete=models.PROTECT)
    approver = models.ForeignKey(Employees, on_delete=models.PROTECT)
    is_approved = models.BooleanField(default=False)
    is_rejected = models.BooleanField(default=False)
    approver_notes = models.CharField(max_length=2000)


class VacationCancellationApprovals(models.Model):
    id = models.BigAutoField(primary_key=True)
    request = models.ForeignKey(Vacation, on_delete=models.PROTECT, related_name="cancellation_approvals")
    approver = models.ForeignKey(Employees, on_delete=models.PROTECT)
    is_approved = models.BooleanField(default=False)
    is_rejected = models.BooleanField(default=False)
    approver_notes = models.CharField(max_length=2000, default="")


class DailyReportEmployees(models.Model):
    id = models.BigAutoField(primary_key=True)
    report = models.ForeignKey(DailyReports, on_delete=models.PROTECT)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    hours = models.DecimalField(
        max_digits=6, decimal_places=2, blank=True, null=True)


class MetricCategories(models.Model):
    id = models.BigAutoField(primary_key=True)
    number = models.IntegerField(default=0)
    metric = models.ForeignKey(Metrics, on_delete=models.PROTECT)
    # 1 = none 2 = learning puttying materials 3 = proficient
    description = models.CharField(max_length=1000)

    def __str__(self):
        return f"{self.metric} {self.number}"


class MetricLevels(models.Model):
    id = models.BigAutoField(primary_key=True)
    level = models.ForeignKey(EmployeeLevels, on_delete=models.PROTECT)
    metric = models.ForeignKey(Metrics, on_delete=models.PROTECT)

    def __str__(self):
        return f"{self.metric} {self.level}"


class ProductionCategory(models.Model):
    id = models.BigAutoField(primary_key=True)
    item1 = models.CharField(max_length=200)
    item2 = models.CharField(max_length=200, null=True, blank=True)
    item3 = models.CharField(max_length=200, null=True, blank=True)
    task = models.CharField(max_length=200, null=True, blank=True)
    unit1 = models.CharField(max_length=200, null=True, blank=True)
    unit2 = models.CharField(max_length=200, null=True, blank=True)
    unit3 = models.CharField(max_length=200, null=True, blank=True)

    def __str__(self):
        return f"{self.item1} {self.item2} {self.item3} {self.task}"


class MetricAssessmentItem(models.Model):
    id = models.BigAutoField(primary_key=True)
    assessment = models.ForeignKey(
        EmployeeReview, on_delete=models.PROTECT, null=True, blank=True)
    note = models.CharField(max_length=2000, null=True, blank=True)
    category = models.ForeignKey(MetricCategories, on_delete=models.PROTECT)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)

    def __str__(self):
        return f"{self.assessment} {self.employee}"


class ProductionItems(models.Model):
    id = models.BigAutoField(primary_key=True)
    value1 = models.DecimalField(
        max_digits=8, decimal_places=2, blank=True, null=True)
    value2 = models.DecimalField(
        max_digits=8, decimal_places=2, blank=True, null=True)
    value3 = models.DecimalField(
        max_digits=8, decimal_places=2, blank=True, null=True)
    unit = models.CharField(max_length=20, blank=True, null=True)  # gals
    unit2 = models.CharField(max_length=20, blank=True, null=True)  # sf
    unit3 = models.CharField(max_length=20, blank=True, null=True)  # lf
    note = models.CharField(max_length=2000, blank=True, null=True)
    is_team = models.BooleanField(default=False)
    team_note = models.CharField(max_length=2000, blank=True, null=True)
    hours = models.DecimalField(
        max_digits=6, decimal_places=2, blank=True, null=True)
    daily_report = models.ForeignKey(
        DailyReports, on_delete=models.PROTECT, blank=True, null=True)
    metric_assessment = models.ForeignKey(
        MetricAssessment, on_delete=models.PROTECT, blank=True, null=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    date = models.DateField(null=True, blank=True)
    team_members = models.IntegerField(default=0, null=True, blank=True)
    task = models.ForeignKey(
        ProductionCategory, on_delete=models.PROTECT, blank=True, null=True)
    description = models.CharField(max_length=2000, blank=True, null=True)
    team_number = models.IntegerField(default=0, null=True, blank=True)

    def __str__(self):
        return f"{self.employee} {self.date}"

class ToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    description = models.CharField(max_length=2000, blank=True, null=True)

    def __str__(self):
        return f"{self.id} {self.description}"

class ScheduledToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    master = models.ForeignKey(ToolboxTalks, on_delete=models.PROTECT, null=True)
    date = models.DateField(null=True, blank=True)
    description = models.CharField(max_length=2000, blank=True, null=True) #use this only for a custom one
    is_all_employees = models.BooleanField(default=True)
    notes = models.CharField(max_length=2000, blank=True, null=True)

    def link_has_been_viewed(self,employee):
        if ViewedToolboxTalks.objects.filter(employee=employee, master=self).exists():
            return True
        else:
            return False

class CompletedToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    date = models.DateField(null=True, blank=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    master = models.ForeignKey(ScheduledToolboxTalks, on_delete=models.PROTECT)
    is_excused = models.BooleanField(default=False)


class GroupToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    job = models.ForeignKey('jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)
    Foreman = models.ForeignKey(Employees, on_delete=models.PROTECT)
    date_completed = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.Foreman} {self.date_completed}"


class GroupToolboxTalkCompletedToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    group_toolbox_talk = models.ForeignKey(GroupToolboxTalks, on_delete=models.CASCADE)
    completed_toolbox_talk = models.ForeignKey(CompletedToolboxTalks, on_delete=models.PROTECT)

    class Meta:
        unique_together = ('group_toolbox_talk', 'completed_toolbox_talk')


class GroupToolboxTalkViews(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    scheduled_toolbox_talk = models.ForeignKey(ScheduledToolboxTalks, on_delete=models.CASCADE)
    viewed_english = models.BooleanField(default=False)
    viewed_spanish = models.BooleanField(default=False)
    viewed_english_time = models.DateTimeField(blank=True, null=True)
    viewed_spanish_time = models.DateTimeField(blank=True, null=True)

    class Meta:
        unique_together = ('employee', 'scheduled_toolbox_talk')


class ViewedToolboxTalks(models.Model):
    id = models.BigAutoField(primary_key=True)
    date = models.DateField(null=True, blank=True)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    master = models.ForeignKey(ScheduledToolboxTalks, on_delete=models.PROTECT)
    language = models.CharField(max_length=50, blank=True, null=True)  # This will say English or Spanish

class RespiratorClearance(models.Model):
    id = models.BigAutoField(primary_key=True)
    employee = models.ForeignKey(Employees, on_delete=models.CASCADE)
    date_created = models.DateField(null=True, blank=True)
    date_completed = models.DateField(null=True, blank=True)
    is_physician_required = models.BooleanField(default=False) #this is true if the employee requested it
    is_physician_actually_required = models.BooleanField(default=False)
    physician_approved = models.BooleanField(default=False)
    approved_for_use = models.BooleanField(default=False)
    date_approved = models.DateField(blank=True, null=True)
    certification = models.ForeignKey(Certifications, on_delete=models.CASCADE, null=True)

class RespiratorClearance1(models.Model):
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    do_you_smoke = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    how_many_cigarettes = models.IntegerField(default=0, blank=True, null=True)
    how_many_years = models.IntegerField(default=0, blank=True, null=True)
    do_you_have_seizures = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    seizures_year_diagnosed = models.IntegerField(default=0, blank=True, null=True)
    seizures_difficulties = models.CharField(max_length=2000, blank=True, null=True)
    do_you_have_diabetes = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    diabetes_year_diagnosed = models.IntegerField(default=0, blank=True, null=True)
    diabetes_difficulties = models.CharField(max_length=2000, blank=True, null=True)
    allergic_reactions = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    claustrophobia = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    trouble_smelling = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    asbestosis = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    asthma = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    chronic_bronchitis = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    emphysema = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    pneumonia = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    tuberculosis = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    silicosis = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    pneumothorax = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    lung_cancer = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    broken_ribs = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    chest_injuries = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other_lung_problems = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    lung_problem_explanation = models.CharField(max_length=2000, blank=True, null=True)

class RespiratorClearance2(models.Model):
    #PAGE 7
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    breath_shortness = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    coughing_issues = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    wheezing_issues = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    chest_pain = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other_lung_problems = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    lung_problem_explanation = models.CharField(max_length=2000, blank=True, null=True)
    heart_attack = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    stroke = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    angina = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    heart_failure = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    swelling = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    arrhythmia = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    high_blood_pressure = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other_heart_problem = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    heart_problem_explanation = models.CharField(max_length=2000, blank=True, null=True)


class RespiratorClearance3(models.Model):
    # page 11
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    chest_pain = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    heart_skipping = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    heartburn = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    explanation = models.CharField(max_length=2000, blank=True, null=True)
    #page 12
    breathing_medication = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    heart_medication = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    blood_pressure_medication = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    seizure_medication = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    medication_explanation = models.CharField(max_length=2000, blank=True, null=True)


class RespiratorClearance4(models.Model):
    #page 13
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    worn_respirator = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    respirator_type = models.CharField(max_length=2000, blank=True, null=True)
    eye_irritation = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("N/A", "Not Applicable"),("Please Select", "Please Select")], default="Please Select")
    allergies = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("N/A", "Not Applicable"),("Please Select", "Please Select")], default="Please Select")
    anxiety = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("N/A", "Not Applicable"),("Please Select", "Please Select")], default="Please Select")
    weakness = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("N/A", "Not Applicable"),("Please Select", "Please Select")], default="Please Select")
    other_problem = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("N/A", "Not Applicable"),("Please Select", "Please Select")], default="Please Select")
    explanation = models.CharField(max_length=2000, blank=True, null=True)



class RespiratorClearance5(models.Model):
    #page 14
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    home_exposure = models.CharField(max_length=20,
                                choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")],
                                default="Please Select")
    home_exposure_explained = models.CharField(max_length=2000, blank=True, null=True)
    asbestos = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    silica = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    tungsten_cobalt = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    beryllium = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    aluminum = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    coal = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    iron = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    tin = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    dusty_environments = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other_exposure = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    explanation = models.CharField(max_length=2000, blank=True, null=True)


class RespiratorClearance6(models.Model):
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    #page 16
    second_job = models.CharField(max_length=2000, blank=True, null=True)
    previous_occupations = models.CharField(max_length=2000, blank=True, null=True)
    hobbies = models.CharField(max_length=2000, blank=True, null=True)
    military_exposure = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    hazmat_team = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    other_medications = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")], default="Please Select")
    list_medications = models.CharField(max_length=2000, blank=True, null=True)
    physician = models.CharField(max_length=20, choices=[("Yes", "Yes"), ("No", "No"), ("Please Select", "Please Select")],default="Please Select")


class RespiratorNotes(models.Model):
    id = models.BigAutoField(primary_key=True)
    main = models.ForeignKey(RespiratorClearance, on_delete=models.CASCADE)
    date = models.DateField()
    employee = models.ForeignKey(Employees, on_delete=models.CASCADE)
    note = models.CharField(max_length=2000, blank=True, null=True)

class ScheduledToolboxTalkEmployees(models.Model):
    scheduled = models.ForeignKey(ScheduledToolboxTalks, on_delete=models.CASCADE)
    employee = models.ForeignKey(Employees, on_delete=models.PROTECT)
    job = models.ForeignKey('jobs.Jobs', on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        unique_together = ('scheduled', 'employee', 'job')


