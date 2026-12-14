
from changeorder.models import ClientJobRoles, ChangeOrders, Wallcovering_Change_Orders
from collections import defaultdict
from console.misc import Email, get_client_ip, is_internal_ip, send_safety_inspection_email
from console.models import *
from datetime import date
from dateutil.parser import parse as parse_date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import HttpResponse
from django.db.models import Q, Max, Count, F
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_tables2 import RequestConfig
from employees.forms import JobsiteSafetyInspectionForm
from employees.models import *
from employees.models import Employees
from equipment.filters import JobsFilter
from equipment.models import Inventory
from equipment.tables import JobsTable
from jobs.filters import JobNotesFilter
from jobs.JobMisc import (
    start_date_change,
    gerloff_super_change,
    gerloff_estimator_pm_change,
    reassign_open_work_order_tasks,
    ensure_work_order_task,
    ensure_start_date_task,
    complete_start_date_tasks,
    complete_all_job_tasks,
)
from jobs.models import *
from jobs.models import ClockSharkTimeEntry, Jobs
from jobs.models import Jobs
from rentals.models import Rentals
import shutil
from subcontractors.models import *
from submittals.models import *
from submittals.models import *
from wallcovering.models import (
    Wallcovering,
    WallcoveringNotes,
    Packages,
    OutgoingItem,
    OrderItems,
    Pending_Orders,
)
import csv
import json
import logging
import openpyxl
import os
import os.path
import requests
import uuid
import re
from urllib.parse import quote as urlquote

from jobs.exchange_public_folders import (
    ExchangeConfigError,
    ExchangeFolderNotFound,
    copy_exchange_item_to_job_public_folder,
    get_job_public_folder_email,
    get_job_public_folder_email_attachment,
    list_job_public_folder_emails,
)

logger = logging.getLogger(__name__)


def _complete_work_order_pm_task(job, employee=None):
    work_order_tasks = (
        PMTasks.objects
        .filter(
            job=job,
            is_work_order=True,
            date_completed__isnull=True,
        )
        .select_related("assigned_employee", "added_by")
    )
    completed_count = 0
    for work_order_task in work_order_tasks:
        work_order_task.date_started = work_order_task.date_started or date.today()
        work_order_task.date_completed = date.today()
        work_order_task.save(update_fields=["date_started", "date_completed"])
        PMTaskNotes.objects.create(
            task=work_order_task,
            employee=employee or work_order_task.assigned_employee or work_order_task.added_by,
            date=date.today(),
            description="Task Finished",
        )
        completed_count += 1

    return completed_count


@login_required(login_url='/accounts/login')
def change_start_date(request, jobnumber, previous, super, filter):
    # jobnumber is the job number you are changing
    # previous is either "jobpage"(job_page) or "super"(super_home)
    # super is if super_home was filtered to a certain superintendent
    # filter is if super_home was filtered to UPCOMING or ALL. OR, it is set to JOB for job page

    jobs = Jobs.objects.get(job_number=jobnumber)
    format_date = jobs.start_date.strftime("%Y-%m-%d")
    previous_page = previous
    if request.method == 'POST':
        if 'is_active' in request.POST:
            if jobs.is_active == False:
                status = 1
            else:
                status = 3
        elif jobs.is_active == True:
            status = 2
        else:
            status = 3
        if str(jobs.start_date) != str(request.POST['start_date']):
            start_date_change(jobs, request.POST['start_date'], status, request.POST['date_note'],
                              Employees.objects.get(user=request.user), True)
        elif status != 3:
            start_date_change(jobs, request.POST['start_date'], status, request.POST['date_note'],
                              Employees.objects.get(user=request.user), False)
        else:
            if 'follow_up' in request.POST or request.POST['date_note'] != "":
                jobs.start_date_checked = date.today()
                if request.POST['date_note'] != "":
                    JobNotes.objects.create(job_number=jobs,
                                            note="Start Date is Still: " + str(request.POST['start_date']) + ". " +
                                                 request.POST['date_note'],
                                            type="auto_start_date_note",
                                            user=Employees.objects.get(user=request.user),
                                            date=date.today())
                jobs.save()
        if previous == 'jobpage':
            if filter == 'JOB':
                return redirect('job_page', jobnumber=jobnumber)
            else:
                return redirect('jobs_home')
        else:
            return redirect('super_home', super=super)
    return render(request, "change_start_date.html",
                  {'jobs': jobs, 'formatdate': format_date,
                   'notes': JobNotes.objects.filter(job_number=jobnumber, type="auto_start_date_note"),
                   'previous_page': previous_page, 'selected_super': super,
                   'selected_filter': filter})


def change_gpsuper(request, jobnumber, previous):
    jobs = Jobs.objects.get(job_number=jobnumber)
    previous_page = previous
    employees = Employees.objects.exclude(job_title__description="Painter")
    if request.method == 'POST':
        gerloff_super_change(jobs, Employees.objects.get(id=request.POST['select_gpsuper']),
                             Employees.objects.get(user=request.user))
        if previous == 'jobpage':
            return redirect('job_page', jobnumber=jobnumber)
        else:
            return redirect('super_home', super='ALL')
    return render(request, "change_gpsuper.html",
                  {'jobs': jobs, 'previous_page': previous_page, 'employees': employees})


def get_client_employees_ajax(request):
    client_id = request.GET.get('client_id')

    if not client_id:
        return JsonResponse({
            'success': False,
            'employees': []
        })

    employees = ClientEmployees.objects.filter(
        id_id=client_id,
        is_active=True
    ).order_by('name')

    employee_list = []

    for employee in employees:
        employee_list.append({
            'person_pk': employee.person_pk,
            'name': employee.name,
            'email': employee.email or '',
            'has_email': bool(employee.email),
        })

    return JsonResponse({
        'success': True,
        'employees': employee_list
    })


def get_client_employee_ajax(request):
    person_pk = request.GET.get('person_pk')

    if not person_pk:
        return JsonResponse({
            'success': False,
            'error': 'Missing client employee.'
        })

    try:
        client_employee = ClientEmployees.objects.get(person_pk=person_pk)
    except ClientEmployees.DoesNotExist:
        return JsonResponse({
            'success': False,
            'error': 'Client employee not found.'
        })

    return JsonResponse({
        'success': True,
        'name': client_employee.name or '',
        'phone': client_employee.phone or '',
        'email': client_employee.email or '',
    })


@login_required(login_url='/accounts/login')
def change_estimator_pm_ajax(request):
    job_number = request.GET.get("job_number")
    estimator_id = request.GET.get("select_estimator")
    project_manager_id = request.GET.get("select_project_manager")

    if not job_number or not estimator_id or not project_manager_id:
        return JsonResponse({
            "success": False,
            "email_sent": False,
            "email_message": "Missing job, estimator, or project manager."
        })

    try:
        job = Jobs.objects.get(job_number=job_number)
        estimator = Employees.objects.exclude(job_title__description="Painter").get(id=estimator_id)
        project_manager = Employees.objects.exclude(job_title__description="Painter").get(id=project_manager_id)
        author = Employees.objects.get(user=request.user)

        email_result = gerloff_estimator_pm_change(job, estimator, project_manager, author)

        return JsonResponse({
            "success": True,
            "email_sent": email_result["email_sent"],
            "email_message": email_result["email_message"],
            "estimator_id": estimator.id,
            "estimator_name": str(estimator),
            "project_manager_id": project_manager.id,
            "project_manager_name": str(project_manager),
        })
    except Jobs.DoesNotExist:
        return JsonResponse({
            "success": False,
            "email_sent": False,
            "email_message": "Job not found."
        })
    except Employees.DoesNotExist:
        return JsonResponse({
            "success": False,
            "email_sent": False,
            "email_message": "Estimator, project manager, or current user employee record not found."
        })


@login_required(login_url='/accounts/login')
def update_job_info(request, jobnumber):
    send_data = {}

    selectedjob = Jobs.objects.get(job_number=jobnumber)
    send_data['selectedjob'] = selectedjob

    allclients = Clients.objects.order_by('company')
    send_data['allclients'] = allclients

    pms = ClientEmployees.objects.values('name', 'id', 'person_pk')
    prices_json = json.dumps(list(pms), cls=DjangoJSONEncoder)
    send_data['data'] = prices_json

    estimators = Employees.objects.exclude(job_title__description='Painter')
    send_data['estimators'] = estimators

    superintendents = Employees.objects.exclude(job_title__description='Painter')
    send_data['superintendents'] = superintendents

    notes = JobNotes.objects.filter(job_number=jobnumber)
    send_data['notes'] = notes

    selectedclient = Clients.objects.get(id=selectedjob.client.id)
    pms_filter = ClientEmployees.objects.filter(
        id=selectedclient.id,
        is_active=True
    ).order_by('name')
    send_data['pms_filter'] = pms_filter

    if selectedjob.start_date:
        startdate = selectedjob.start_date.strftime("%Y-%m-%d")
    else:
        startdate = ""
    send_data['startdate'] = startdate

    def checkbox_value(name):
        return name in request.POST

    def blank_to_none(value):
        value = request.POST.get(value, "").strip()
        return value if value != "" else None

    if request.method == 'POST':
        section = request.POST.get('section')

        # 1 - job_name, address, city, state
        if section == "basic_info":
            selectedjob.job_name = request.POST.get('job_name', '').strip()
            selectedjob.address = request.POST.get('address', '').strip()
            selectedjob.city = request.POST.get('city', '').strip()
            selectedjob.state = request.POST.get('state', '').strip().upper()
            selectedjob.save()

        # 2 - work order, security clearance, off-hours, submittals, bond
        elif section == "job_requirements":
            selectedjob.is_work_order_done = checkbox_value('is_work_order_done')
            selectedjob.is_on_base = checkbox_value('on_base2')
            selectedjob.is_off_hours = checkbox_value('off_hours')
            selectedjob.is_start_date_guessed = checkbox_value('is_start_date_guessed')
            selectedjob.submittals_needed = checkbox_value('has_submittals')
            selectedjob.is_bonded = checkbox_value('is_bonded')
            selectedjob.save()
            acting_employee = Employees.objects.filter(user=request.user).first()
            if selectedjob.is_start_date_guessed:
                ensure_start_date_task(selectedjob, acting_employee)
            else:
                complete_start_date_tasks(selectedjob, employee=acting_employee)
            if selectedjob.is_work_order_done:
                _complete_work_order_pm_task(
                    selectedjob,
                    employee=Employees.objects.filter(user=request.user).first(),
                )
            else:
                ensure_work_order_task(selectedjob, acting_employee)

        # 3 - wage rates, spray and brush/roll rates
        elif section == "wage_rates":
            selectedjob.is_wage_scale = checkbox_value('is_wage_rate')
            selectedjob.spray_scale = request.POST.get('spray_scale', '').strip()
            selectedjob.brush_role = request.POST.get('brush_role', '').strip()
            selectedjob.save()

        # 4 - contract status and coi status
        elif section == "contract_coi_status":
            selectedjob.contract_status = request.POST.get('contract_status')
            selectedjob.insurance_status = request.POST.get('insurance_status')
            selectedjob.save()

        # 5 - select new company / create new company
        elif section == "select_new_company":
            new_client_name = request.POST.get('new_client', '').strip()
            new_client_phone = request.POST.get('new_client_phone', '').strip()
            new_client_bid_email = request.POST.get('new_client_bid_email', '').strip()

            if new_client_name:
                client = Clients.objects.create(
                    company=new_client_name,
                    phone=new_client_phone,
                    bid_email=new_client_bid_email
                )
                selectedjob.client = client
                selectedjob.save()

        # 6 - change company
        elif section == "change_company":
            selected_company = request.POST.get('select_company')

            if not selected_company:
                send_data['error_message'] = "Please select a company."
                return render(request, 'update_job_info.html', send_data)

            # Add New Company
            if selected_company == "add_new":
                new_client_name = request.POST.get('new_client', '').strip()
                new_client_phone = request.POST.get('new_client_phone', '').strip()
                new_client_bid_email = request.POST.get('new_client_bid_email', '').strip()

                new_company_pm_name = request.POST.get('new_company_pm_name', '').strip()
                new_company_pm_email = request.POST.get('new_company_pm_email', '').strip()

                if not new_client_name:
                    send_data['error_message'] = "Company name is required."
                    return render(request, 'update_job_info.html', send_data)

                if not new_company_pm_name:
                    send_data['error_message'] = "PM Name is required."
                    return render(request, 'update_job_info.html', send_data)

                if not new_company_pm_email:
                    send_data['error_message'] = "PM Email is required."
                    return render(request, 'update_job_info.html', send_data)

                new_client = Clients.objects.create(
                    company=new_client_name,
                    phone=new_client_phone,
                    bid_email=new_client_bid_email
                )

                client_employee = ClientEmployees.objects.create(
                    id=new_client,
                    name=new_company_pm_name,
                    email=new_company_pm_email
                )

                selectedjob.client = new_client
                selectedjob.client_Pm = client_employee
                selectedjob.client_Super = None
                selectedjob.save()

            # Change to Existing Company
            else:
                new_client = Clients.objects.get(id=selected_company)

                if new_client.id == selectedjob.client.id:
                    send_data['error_message'] = "Please select a different company."
                    return render(request, 'update_job_info.html', send_data)

                selected_client_employee = request.POST.get('select_client_employee')

                if selected_client_employee == "add_new":
                    new_employee_name = request.POST.get('new_client_employee_name', '').strip()
                    new_employee_email = request.POST.get('new_client_employee_email', '').strip()

                    if not new_employee_name:
                        send_data['error_message'] = "Please enter a name for the new client employee."
                        return render(request, 'update_job_info.html', send_data)

                    if not new_employee_email:
                        send_data['error_message'] = "Please enter an email address for the new client employee."
                        return render(request, 'update_job_info.html', send_data)

                    client_employee = ClientEmployees.objects.create(
                        id=new_client,
                        name=new_employee_name,
                        email=new_employee_email
                    )

                else:
                    if not selected_client_employee:
                        send_data['error_message'] = "Please select a client employee."
                        return render(request, 'update_job_info.html', send_data)

                    client_employee = ClientEmployees.objects.get(
                        person_pk=selected_client_employee,
                        id=new_client
                    )

                    if not client_employee.email:
                        existing_client_employee_email = request.POST.get(
                            'existing_client_employee_email',
                            ''
                        ).strip()

                        if not existing_client_employee_email:
                            send_data['error_message'] = (
                                f"{client_employee.name} does not have an email address. "
                                "Please enter an email address before changing the company."
                            )
                            return render(request, 'update_job_info.html', send_data)

                        client_employee.email = existing_client_employee_email
                        client_employee.save()

                selectedjob.client = new_client
                selectedjob.client_Pm = client_employee
                selectedjob.client_Super = None
                selectedjob.save()

        # 7 - change PM
        elif section == "change_pm":
            select_pm = request.POST.get('select_pm')
            new_pm_name = request.POST.get('new_pm', '').strip()
            new_pm_phone = request.POST.get('new_pm_phone', '').strip()
            new_pm_email = request.POST.get('new_pm_email', '').strip()

            if not select_pm:
                send_data['error_message'] = "Please select a PM."
                return render(request, 'update_job_info.html', send_data)

            if not new_pm_email:
                send_data['error_message'] = "PM email address is required."
                return render(request, 'update_job_info.html', send_data)

            if select_pm == 'add_new':
                if not new_pm_name:
                    send_data['error_message'] = "PM name is required."
                    return render(request, 'update_job_info.html', send_data)

                client_pm = ClientEmployees.objects.create(
                    id=selectedjob.client,
                    name=new_pm_name,
                    phone=new_pm_phone,
                    email=new_pm_email
                )

                selectedjob.client_Pm = client_pm

            else:
                client_pm = ClientEmployees.objects.get(
                    person_pk=select_pm,
                    id=selectedjob.client
                )

                # This lets you fill in a missing email from the existing input.
                client_pm.name = new_pm_name or client_pm.name
                client_pm.phone = new_pm_phone
                client_pm.email = new_pm_email
                client_pm.save()

                selectedjob.client_Pm = client_pm

            selectedjob.save()

        # 8 - change super
        elif section == "change_super":
            select_super = request.POST.get('select_super')

            if select_super == 'not_sure':
                selectedjob.client_Super = None

            elif select_super == 'add_new':
                client_super = ClientEmployees.objects.create(
                    id=selectedjob.client,
                    name=request.POST.get('new_super', '').strip(),
                    phone=request.POST.get('new_super_phone', '').strip(),
                    email=request.POST.get('new_super_email', '').strip()
                )
                selectedjob.client_Super = client_super

            elif select_super:
                selectedjob.client_Super = ClientEmployees.objects.get(person_pk=select_super)

                selectedjob.client_Super.name = request.POST.get('new_super', selectedjob.client_Super.name).strip()
                selectedjob.client_Super.phone = request.POST.get('new_super_phone', selectedjob.client_Super.phone).strip()
                selectedjob.client_Super.email = request.POST.get('new_super_email', selectedjob.client_Super.email).strip()
                selectedjob.client_Super.save()

            selectedjob.save()

        # 9 - change estimator
        elif section == "change_estimator":
            select_gpestimator = request.POST.get('select_gpestimator')
            if select_gpestimator:
                selectedjob.estimator = Employees.objects.get(id=select_gpestimator)
                selectedjob.save()

        # 10 - is T&M job and NTE amount
        elif section == "tm_job":
            selectedjob.is_t_m_job = checkbox_value('is_t_m_job')
            selectedjob.t_m_nte_amount = blank_to_none('t_m_nte_amount')
            selectedjob.save()

        # 11 - PO number
        elif section == "po_number":
            selectedjob.po_number = blank_to_none('po_number')
            selectedjob.save()

        # 12 - total contract amount
        elif section == "contract_amount":
            selectedjob.contract_amount = blank_to_none('contract_amount')
            selectedjob.save()

        # 13 - paint and wallcovering checks, budgets
        elif section == "scope_budgets":
            selectedjob.has_paint = checkbox_value('has_paint')
            selectedjob.has_wallcovering = checkbox_value('has_wallcovering')
            selectedjob.painting_budget = blank_to_none('painting_budget')
            selectedjob.wallcovering_budget = blank_to_none('wallcovering_budget')
            selectedjob.save()

        # 14 - summarize job scope
        elif section == "job_scope":
            selectedjob.notes = request.POST.get('email_job_note', '').strip()
            selectedjob.save()

        return redirect('update_job_info', jobnumber=selectedjob.job_number)

    return render(request, 'update_job_info.html', send_data)


def audit_MC_open_jobs2(request):
    send_data = {}
    if request.method == 'POST':
        if 'upload_file' in request.FILES:
            fileitem = request.FILES['upload_file']
            fn2 = os.path.join(settings.MEDIA_ROOT, "job_upload", "Temp.xlsx")
            open(fn2, 'wb').write(fileitem.file.read())
            wb_obj = openpyxl.load_workbook(filename=request.FILES['upload_file'].file)
            sheet_obj = wb_obj["Booked"]
            # client_name = sheet_obj.cell(row=16, column=2).value
            needs_to_be_opened = []
            needs_to_be_closed = []
            needs_to_be_labor_done = []
            not_found = []
            open_jobs = []
            labor_done = []
            needs_to_not_be_labor_done = []
            closed_but_equipment = []
            closed_but_subs = []
            superintendents = []
            superintendenterrors=[]
            error_message = ""
            a = 3
            while sheet_obj.cell(row=a, column=1).value != None:
                mc_labor_done = 0
                superintendents.append({'job_number': sheet_obj.cell(row=a, column=1).value,
                                        'super': sheet_obj.cell(row=a, column=7).value})
                a = a + 1
                if a > 200000:
                    break
            for x in Jobs.objects.filter(is_closed=False):  # scroll through open jobs in Trinity
                if x.superintendent:

                    print("NOTHING")
                    # trinitysuper = x.superintendent.first_name
                    # mcsuper = "couldn't find"
                    # for y in superintendents:
                    #     if y['job_number'] == x.job_number:
                    #         mcsuper = y['super']
                    #         if mcsuper == 'Sub' and not trinitysuper == 'Victor':
                    #             superintendenterrors.append('Job ' + str(x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                    #         elif mcsuper == 'Steve' and not trinitysuper == 'Steve':
                    #             superintendenterrors.append('Job ' + str(x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                    #         elif mcsuper == 'Ed' and not trinitysuper == 'Edward':
                    #             superintendenterrors.append('Job ' + str(x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                    #         else: superintendenterrors.append('CONGRATS! Job ' + str(x.job_number) + ' has ' + mcsuper + ' in MC, and ' + trinitysuper + ' in Trinity')
                    #         break
                else:
                    for y in superintendents:
                        if y['job_number'] == x.job_number:
                            if y['super']:
                                superintendenterrors.append('Job ' + str(x.job_number) + ' has ' + y['super'] + ' in MC, but no Super in Trinity')
                            else:
                                superintendenterrors.append('CONGRATS AGAIN! Job ' + str(
                                    x.job_number) + ' has no Super in MC, and also no Super in Trinity')

                            break
            print(superintendenterrors)
    return redirect("/")

@login_required(login_url='/accounts/login')
def audit_MC_open_jobs(request):
    send_data = {}
    if request.method == 'POST':
        if 'upload_file' in request.FILES:
            def normalize_mc_job_number(value):
                if value is None:
                    return ""
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                return str(value).strip()

            note_user = Employees.objects.filter(user=request.user).first()
            fileitem = request.FILES['upload_file']
            fn2 = os.path.join(settings.MEDIA_ROOT, "job_upload", "Temp.xlsx")
            open(fn2, 'wb').write(fileitem.file.read())
            wb_obj = openpyxl.load_workbook(filename=request.FILES['upload_file'].file)
            sheet_obj = wb_obj["Booked"]
            # client_name = sheet_obj.cell(row=16, column=2).value
            needs_to_be_opened = []
            needs_to_be_closed = []
            needs_to_be_labor_done = []
            not_found = []
            open_jobs = []
            labor_done = []
            needs_to_not_be_labor_done = []
            closed_but_equipment = []
            closed_but_subs = []
            superintendents = []
            superintendenterrors = []
            error_message = ""
            a = 3
            while sheet_obj.cell(row=a, column=1).value != None:
                mc_labor_done = 0
                job_number = normalize_mc_job_number(sheet_obj.cell(row=a, column=1).value)
                superintendents.append({'job_number': job_number, 'super':sheet_obj.cell(row=a, column=7).value})
                if sheet_obj.cell(row=a, column=18).value == "Open":  #if open in MC
                    open_jobs.append(job_number)
                    if sheet_obj.cell(row=a, column=25).value != None:  #job has been marked labor done in MC
                        mc_labor_done = 1
                    if Jobs.objects.filter(job_number=job_number).exists():  #job exists in Trinity
                        job = Jobs.objects.get(job_number=job_number)
                        if job.is_closed == True:
                            job.is_closed = False
                            job.save()
                            JobNotes.objects.create(
                                job_number=job,
                                note="Job reopened by MC Booked Jobs upload because Management Console listed this job as Open.",
                                type="auto_misc_note",
                                user=note_user,
                                date=date.today()
                            )
                            needs_to_be_opened.append({'job_number': job_number, 'job_name': job.job_name})
                        if mc_labor_done == 1:
                            labor_done.append({'job_number': job_number, 'job_name': job.job_name})
                            if job.is_labor_done is False:
                                # job.is_labor_done = True
                                # job.labor_done_Date = date.today()
                                # job.save()
                                needs_to_be_labor_done.append({'job_number': job_number, 'job_name': job.job_name})
                        else:
                            if job.is_labor_done is True:
                                needs_to_not_be_labor_done.append({'job_number': job_number, 'job_name': job.job_name})
                    else:
                        not_found.append(job_number)
                a = a + 1
                if a > 200000:
                    break
            for x in Jobs.objects.filter(is_closed=False): #scroll through open jobs in Trinity
                if x.superintendent:
                    trinitysuper = x.superintendent.first_name
                    mcsuper = "couldn't find"
                    for y in superintendents:
                        if y['job_number'] == x.job_number:
                            mcsuper = y['super']
                            if mcsuper == 'Sub' and not trinitysuper == 'Victor':
                                superintendenterrors.append('Job ' + str(
                                    x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                            elif mcsuper == 'Steve' and not trinitysuper == 'Steve':
                                superintendenterrors.append('Job ' + str(
                                    x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                            elif mcsuper == 'Ed' and not trinitysuper == 'Edward':
                                superintendenterrors.append('Job ' + str(
                                    x.job_number) + ' has ' + mcsuper + ' in MC, but ' + trinitysuper + ' in Trinity')
                            break
                else:
                    for y in superintendents:
                        if y['job_number'] == x.job_number:
                            if y['super']:
                                superintendenterrors.append('Job ' + str(x.job_number) + ' has ' + y[
                                    'super'] + ' in MC, but no Super in Trinity')
                            break
                if x.job_number not in open_jobs:
                    if Inventory.objects.filter(job_number=x, is_closed=False).exists():
                        closed_but_equipment.append({'job_number': x.job_number, 'job_name': x.job_name})
                        message = "Job: " + x.job_name + " is closed. The following equipment is assigned to the job and must be returned immediately!\n "
                        recipients = ["admin1@gerloffpainting.com", "admin2@gerloffpainting.com",
                                      "warehouse@gerloffpainting.com", "joe@gerloffpainting.com"]
                        if x.superintendent.email is None:
                            message = message + "\n No email address for " + str(x.superintendent)
                        else:
                            recipients.append(x.superintendent.email)
                        for y in Inventory.objects.filter(job_number=x, is_closed=False):
                            if y.number:
                                message = message + "\n -" + y.item + " GP Number #" + y.number
                            else:
                                message = message + "\n -" + y.item + " -No GP Number! "
                        check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
                        sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
                        try:
                            Email.sendEmail("Closed Job - " + x.job_name, message,
                                            recipients, False,sender)
                        except:
                            error_message += message
                    if Subcontracts.objects.filter(is_closed=False, job_number=x).exists():
                        closed_but_subs.append({'job_number': x.job_number, 'job_name': x.job_name})
                        message = "Job: " + x.job_name + " cannot be closed. The following subcontracts are still open!\n "
                        recipients = ["admin1@gerloffpainting.com", "admin2@gerloffpainting.com",
                                      "joe@gerloffpainting.com"]
                        for y in Subcontracts.objects.filter(is_closed=False, job_number=x):
                            if y.po_number:
                                message += "\n -" + y.subcontractor.company + " - PO# " + y.po_number + "! "
                            else:
                                message += "\n -" + y.subcontractor.company + " - PO# N/A!"
                        check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
                        sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
                        try:
                            Email.sendEmail("Closed Job Error- " + x.job_name, message,
                                            recipients, False,sender)
                        except:
                            error_message += message

                    else:
                        needs_to_be_closed.append({'job_number': x.job_number, 'job_name': x.job_name})
                        x.is_closed = True
                        x.was_previously_closed = True
                        x.previously_closed_date = date.today()
                        x.ar_closed_date = date.today()
                        x.save()
                        complete_all_job_tasks(x, employee=note_user)
                        JobNotes.objects.create(
                            job_number=x,
                            note="Job closed by MC Booked Jobs upload because this job was not listed as Open in the uploaded Management Console report. No closed job number was assigned by this upload.",
                            type="auto_misc_note",
                            user=note_user,
                            date=date.today()
                        )
    send_data['closed_but_subs']= closed_but_subs
    send_data['closed_but_equipment'] =closed_but_equipment
    send_data['need_to_be_labor_done'] =needs_to_be_labor_done
    send_data['needs_to_not_be_labor_done'] = needs_to_not_be_labor_done
    send_data['needs_to_be_opened'] = needs_to_be_opened
    send_data['needs_to_be_closed'] = needs_to_be_closed
    send_data['not_found'] = not_found
    send_data['employees'] = Employees.objects.filter(user__isnull=True, active=True)
    send_data['subs'] = Subcontractors.objects.filter(is_inactive=False)
    send_data['error_message'] = "These Emails Failed to send. Please let everyone know. " + error_message
    send_data['superintendenterrors'] = superintendenterrors
    return render(request, 'multi_use_page.html', send_data)


@login_required(login_url='/accounts/login')
def upload_new_job(request):
    if request.method == 'POST':

        if 'server_file_path' in request.POST:
            secret = request.headers.get("X-Excel-Secret")

            if secret != "GerloffWorkOrder2026":
                return HttpResponse("Unauthorized", status=401)

            server_file_path = request.POST.get("server_file_path", "").strip()

            if not os.path.exists(server_file_path):
                return HttpResponse(f"File not found: {server_file_path}", status=404)

            allowed_root = r"\\gp2022\company\jobs\job_uploads"

            if not server_file_path.lower().startswith(allowed_root.lower()):
                return HttpResponse("Invalid file path", status=403)

            temp_path = os.path.join(settings.MEDIA_ROOT, "job_upload", "Temp.xlsx")

            shutil.copyfile(server_file_path, temp_path)

            return HttpResponse("OK")
        if 'upload_file' in request.FILES:
            fileitem = request.FILES['upload_file']
            fn = os.path.basename(fileitem.name)
            fn2 = os.path.join(settings.MEDIA_ROOT, "job_upload", "Temp.xlsx")
            open(fn2, 'wb').write(fileitem.file.read())
            send_data = {}

            # wb_obj = openpyxl.load_workbook(filename=request.FILES['upload_file'].file)
            wb_obj = openpyxl.load_workbook(fn2)
            sheet_obj = wb_obj["Data"]
            client_name = sheet_obj.cell(row=16, column=2).value
            pm_name = sheet_obj.cell(row=19, column=2).value
            send_data['job_name'] = sheet_obj.cell(row=38, column=2).value
            send_data['job_number'] = sheet_obj.cell(row=25, column=2).value
            send_data['new_client'] = client_name
            send_data['new_pm_name'] = sheet_obj.cell(row=19, column=2).value
            send_data['new_pm_phone'] = sheet_obj.cell(row=20, column=2).value
            send_data['new_pm_email'] = sheet_obj.cell(row=21, column=2).value
            send_data['new_super_name'] = sheet_obj.cell(row=22, column=2).value
            send_data['new_super_phone'] = sheet_obj.cell(row=23, column=2).value
            send_data['new_super_email'] = sheet_obj.cell(row=24, column=2).value
            if Clients.objects.filter(company=client_name).exists():
                send_data['client'] = Clients.objects.filter(company=client_name).first()
                send_data['pms_filter'] = ClientEmployees.objects.filter(id=Clients.objects.get(company=client_name),is_active=True).order_by('name')
                if ClientEmployees.objects.filter(name=pm_name, id__company=client_name,is_active=True).exists():
                    send_data['pm'] = ClientEmployees.objects.filter(name=pm_name, id__company=client_name).first()
                super_name = sheet_obj.cell(row=22, column=2).value
                if ClientEmployees.objects.filter(name=super_name, id__company=client_name,is_active=True).exists():
                    send_data['super'] = ClientEmployees.objects.filter(name=super_name, id__company=client_name).first()
            if Employees.objects.filter(first_name=sheet_obj.cell(row=39, column=2).value).exists():
                send_data['estimator'] = Employees.objects.filter(first_name=sheet_obj.cell(row=39, column=2).value).first()
            else:
                send_data['estimator_name'] = sheet_obj.cell(row=39, column=2).value
            project_manager_name = sheet_obj.cell(row=251, column=2).value

            if project_manager_name:

                split_name = project_manager_name.strip().split(" ", 1)

                first_name = split_name[0]

                last_name = split_name[1] if len(split_name) > 1 else ""

                employee = Employees.objects.filter(
                    first_name__iexact=first_name,
                    last_name__iexact=last_name
                ).first()

                if employee:
                    send_data['project_manager'] = employee
                else:
                    send_data['project_manager_name'] = project_manager_name
            send_data['all_clients'] = Clients.objects.all()
            send_data['all_employees'] = Employees.objects.exclude(job_title__description="Painter")
            send_data['data'] = json.dumps(list(ClientEmployees.objects.values('name', 'id', 'person_pk')),
                                           cls=DjangoJSONEncoder)
            return render(request, 'job_upload.html', send_data)
        if 'book_job' in request.POST:
            # upload_token = request.POST.get("upload_token")

            temp_path = os.path.join(settings.MEDIA_ROOT, "job_upload", "Temp.xlsx")

            wb_obj = openpyxl.load_workbook(temp_path)

            # upload_path = os.path.join(
            #     settings.MEDIA_ROOT,
            #     "job_upload",
            #     f"{upload_token}.xlsx"
            # )
            #
            # wb_obj = openpyxl.load_workbook(upload_path)
            sheet_obj = wb_obj["Data"]

            if request.POST['select_company'] == 'add_new':
                client = Clients.objects.create(company=request.POST['new_client'],
                                                bid_email=request.POST['new_client_bid_email'],
                                                phone=request.POST['new_client_phone'])

            else:
                client = Clients.objects.get(id=request.POST['select_company'])
                client.company = request.POST['new_client']
                client.bid_email = request.POST['new_client_bid_email']
                client.phone = request.POST['new_client_phone']
                client.save()
            if request.POST['select_pm'] == 'add_new':
                client_pm = ClientEmployees.objects.create(id=client, name=request.POST['new_pm'],
                                                           phone=request.POST['new_pm_phone'],
                                                           email=request.POST['new_pm_email'])

            else:
                client_pm = ClientEmployees.objects.filter(person_pk=request.POST['select_pm']).first()
                client_pm.name = request.POST['new_pm']
                client_pm.phone = request.POST['new_pm_phone']
                client_pm.email = request.POST['new_pm_email']
                client_pm.save()

            gp_estimator = Employees.objects.get(id=request.POST['select_gpestimator'])
            gp_project_manager = Employees.objects.get(id=request.POST['select_project_manager'])
            job_number = sheet_obj.cell(row=25, column=2).value
            job_name = sheet_obj.cell(row=38, column=2).value
            address = sheet_obj.cell(row=40, column=2).value
            city = sheet_obj.cell(row=41, column=2).value
            state = sheet_obj.cell(row=256, column=2).value
            booked_by = sheet_obj.cell(row=27, column=2).value
            if sheet_obj.cell(row=42, column=2).value == "Yes":
                is_on_base = True
            else:
                is_on_base = False
            if sheet_obj.cell(row=47, column=2).value == "Yes":
                is_t_m_job = True
            else:
                is_t_m_job = False
            if sheet_obj.cell(row=3, column=2).value == "Yes":
                contract_status = 1  # received
            elif sheet_obj.cell(row=1, column=2).value == "Yes":
                contract_status = 2  # not received
            else:
                contract_status = 3  # not needed
            if sheet_obj.cell(row=6, column=2).value == "Yes":
                insurance_status = 1
            elif sheet_obj.cell(row=4, column=2).value == "Yes":
                insurance_status = 2
            else:
                insurance_status = 3

            start_date = sheet_obj.cell(row=33, column=2).value
            job = Jobs.objects.create(job_number=job_number, job_name=job_name, address=address, city=city,
                                      state=state,
                                      is_on_base=is_on_base, is_t_m_job=is_t_m_job, contract_status=contract_status,
                                      insurance_status=insurance_status, client=client, start_date=start_date,
                                      booked_date=date.today(), client_Pm=client_pm,
                                      booked_by=booked_by,
                                      estimator=gp_estimator,project_manager=gp_project_manager)

            if request.POST['select_super'] != "not_sure":
                if 'duplicate' in request.POST:
                    job.client_Super = client_pm
                elif request.POST['select_super'] == 'add_new':
                    job.client_Super = ClientEmployees.objects.create(id=client, name=request.POST['new_super'],
                                                                      phone=request.POST['new_super_phone'],
                                                                      email=request.POST['new_super_email'])
                elif request.POST['select_super'] == 'duplicate':
                    job.client_Super = client_pm
                else:
                    job.client_Super = ClientEmployees.objects.get(person_pk=request.POST['select_super'])

            if sheet_obj.cell(row=44, column=2).value: job.brush_role = sheet_obj.cell(row=44, column=2).value
            if sheet_obj.cell(row=45, column=2).value: job.spray_scale = sheet_obj.cell(row=45, column=2).value
            if sheet_obj.cell(row=48, column=2).value: job.t_m_nte_amount = sheet_obj.cell(row=48, column=2).value
            if sheet_obj.cell(row=74, column=2).value: job.contract_amount = sheet_obj.cell(row=74, column=2).value
            if sheet_obj.cell(row=76, column=2).value: job.painting_budget = sheet_obj.cell(row=76, column=2).value
            if sheet_obj.cell(row=77, column=2).value: job.wallcovering_budget = sheet_obj.cell(row=77, column=2).value
            if sheet_obj.cell(row=43, column=2).value: job.is_wage_scale = True
            if sheet_obj.cell(row=57, column=2).value: job.special_paint_needed = True
            if sheet_obj.cell(row=29, column=2).value: job.has_paint = True
            if sheet_obj.cell(row=30, column=2).value: job.has_wallcovering = True
            if sheet_obj.cell(row=248, column=2).value: job.is_start_date_guessed = True
            if sheet_obj.cell(row=52, column=2).value:
                job.submittals_needed = False
            else:
                job.submittals_needed = True
            if sheet_obj.cell(row=18, column=2).value: job.po_number = sheet_obj.cell(row=18, column=2).value
            if sheet_obj.cell(row=36, column=2).value: job.is_off_hours = True
            job.start_date_checked = date.today()
            job.save()
            booking_employee = Employees.objects.get(user=request.user)
            ensure_work_order_task(job, booking_employee)
            if job.is_start_date_guessed:
                ensure_start_date_task(job, booking_employee)
            if job.has_wallcovering:
                default_wallcovering = Wallcovering.objects.create(
                    job_number=job,
                    pattern="Default at Booking-Please Complete",
                )
                WallcoveringNotes.objects.create(
                    pattern=default_wallcovering,
                    date=date.today(),
                    user=booking_employee,
                    note="Wallcovering added at booking.",
                )
            if job.special_paint_needed:
                Wallcovering.objects.create(
                    job_number=job,
                    pattern="Default at Booking-Please Complete for Special Paint",
                )
            temp_note = "New Job Booked By: " + request.user.first_name + " " + request.user.last_name
            if sheet_obj.cell(row=37, column=2).value: temp_note = temp_note + ": " + sheet_obj.cell(row=37,
                                                                                                     column=2).value
            if sheet_obj.cell(row=60, column=2).value: temp_note = temp_note + ": " + sheet_obj.cell(row=60,
                                                                                                     column=2).value

            JobNotes.objects.create(job_number=job,
                                    note="Start Date at Booking: " + start_date.strftime(
                                        "%m/%d/%Y") + " " + sheet_obj.cell(row=258,
                                                                           column=2).value,
                                    type="auto_start_date_note", date=date.today(),
                                    user=booking_employee)
            JobNotes.objects.create(job_number=job,
                                    note=temp_note,
                                    type="auto_booking_note", date=date.today(),
                                    user=booking_employee)
            email_body = "New Job Booked \n" + job.job_number + "\n" + job.job_name + "\n" + job.client.company
            check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
            try:
                # Email.sendEmail("New Job - " + job.job_name, email_body,
                #                 ['admin1@gerloffpainting.com', 'admin2@gerloffpainting.com', 'joe@gerloffpainting.com'],
                #                 False,sender)
                Email.sendEmail("New Job - " + job.job_name, email_body,
                                ['joe@gerloffpainting.com'],
                                False, sender)
                success = True
            except:
                success = False

            job_state = "Virginia"
            if job.state == "NC":
                job_state="North Carolina"
            payload = {
                #"job_name": job.job_name,
                "job_name": job.job_name,
                "job_number": job.job_number,
                "address": job.address,
                "city": job.city,
                "state": job_state,
                "country": "United States",

            }

            try:
                requests.post(
                    settings.ZAPIER_CREATE_JOB_WEBHOOK,
                    json=payload,
                    timeout=5,
                )
            except requests.RequestException:
                print("PUMPKIN ERROR")
                pass
            if job.submittals_needed:
                SubmittalItems.objects.create(
                    job_number=job,
                    description="Paint Submittal",
                    notes="Created at Booking",
                )
            if job.has_wallcovering:
                SubmittalItems.objects.create(
                    job_number=job,
                    description="Wallcovering Submittal",
                    notes="Created at Booking",
                )

            return redirect('job_page', jobnumber=job.job_number)
    return render(request, "upload_new_job.html")


@login_required(login_url='/accounts/login')
def jobs_home(request):
    send_data = {}
    request_get = request.GET.copy()

    # Default view: Active + Punchlist
    if not any(k in request_get for k in ['search2', 'search9', 'search3', 'search4', 'search5', 'search7', 'search6','search8']):
        request_get['search4'] = 'on'
        request_get['search5'] = 'on'

    if request.method == 'GET':
        if 'table_search' in request_get:
            send_data['table_search'] = request_get['table_search']

        if 'search2' in request_get:
            send_data['search2_exists'] = request_get['search2']
            if request_get['search2'] != 'ALL' and request_get['search2'] != 'UNASSIGNED':
                employee = Employees.objects.get(id=request_get['search2'])
                send_data['selected_supername'] = employee.first_name + " " + employee.last_name
            elif request_get['search2'] == 'UNASSIGNED':
                send_data['selected_supername'] = "Unassigned Super"

        if 'search9' in request_get:
            send_data['search9_exists'] = request_get['search9']
            if request_get['search9'] != 'ALL' and request_get['search9'] != 'UNASSIGNED':
                employee = Employees.objects.get(id=request_get['search9'])
                send_data['selected_project_manager_name'] = employee.first_name + " " + employee.last_name
            elif request_get['search9'] == 'UNASSIGNED':
                send_data['selected_project_manager_name'] = "Unassigned PM"

        if 'search3' in request_get:
            send_data['search3_exists'] = request_get['search3']

        if 'search4' in request_get:
            send_data['search4_exists'] = request_get['search4']

        if 'search5' in request_get:
            send_data['search5_exists'] = request_get['search5']

        if 'search7' in request_get:
            send_data['search7_exists'] = request_get['search7']

        if 'search6' in request_get:
            send_data['search6_exists'] = request_get['search6']
        if 'search8' in request_get:
            send_data['search8_exists'] = request_get['search8']

    jobs_queryset = Jobs.objects.all()

    if 'search6' in request_get:
        jobs_queryset = jobs_queryset.filter(
            is_work_order_done=False,
            is_closed=False,
            start_date__lte=date.today() + timedelta(days=21)
        )
    elif 'search8' in request_get:
        jobs_queryset = jobs_queryset.filter(
            is_work_order_done=False,
            is_closed=False,
            )
    search_jobs = JobsFilter(request_get, queryset=jobs_queryset)
    send_data['search_jobs'] = search_jobs
    send_data['jobstable'] = search_jobs.qs.order_by('start_date')

    send_data['has_filter'] = any(
        field in request_get for field in set(search_jobs.get_fields())
    )
    selected_employee_filters = []
    if send_data.get('selected_supername'):
        selected_employee_filters.append(send_data['selected_supername'])
    if send_data.get('selected_project_manager_name'):
        selected_employee_filters.append(send_data['selected_project_manager_name'])
    send_data['employee_filter_button_text'] = (
        "Filtered by " + " and ".join(selected_employee_filters) if selected_employee_filters else "Filter By Employee"
    )
    send_data['employee_filter_open'] = False
    send_data['supers'] = Employees.objects.filter(job_title__description="Superintendent", active=True)
    send_data['estimator_pm_employees'] = Employees.objects.exclude(
        job_title__description="Painter"
    ).order_by("first_name", "last_name")
    send_data['project_manager_filter_employees'] = (
        Employees.objects
        .filter(project_manager__is_closed=False)
        .distinct()
        .order_by("first_name", "last_name")
    )
    send_data['tickets'] = ChangeOrders.objects.filter(job_number__is_closed=False, is_t_and_m=True,
                                                       is_ticket_signed=False)
    send_data['open_cos'] = ChangeOrders.objects.filter(job_number__is_closed=False, is_closed=False,
                                                        is_approved=False) & ChangeOrders.objects.filter(
        is_t_and_m=False) | ChangeOrders.objects.filter(is_t_and_m=True, is_ticket_signed=True)
    send_data['approved_cos'] = ChangeOrders.objects.filter(job_number__is_closed=False, is_closed=False,
                                                            is_approved=True)
    send_data['equipment'] = Inventory.objects.filter(job_number__is_closed=False, is_closed=False).order_by(
        'inventory_type')
    send_data['rentals'] = Rentals.objects.filter(job_number__is_closed=False, off_rent_number__isnull=True)
    wallcovering2 = Wallcovering.objects.filter(job_number__is_closed=False)
    wc_not_ordereds = []
    for x in wallcovering2:
        if x.orderitems1.count() > 0:
            print(x)
        else:
            wc_not_ordereds.append(x)
    send_data['wc_not_ordereds'] = wc_not_ordereds
    send_data['wc_ordereds'] = OrderItems.objects.filter(wallcovering__job_number__is_closed=False,
                                                         is_satisfied=False)
    send_data['packages'] = Packages.objects.filter(delivery__order__job_number__is_closed=False)
    send_data['deliveries'] = OutgoingItem.objects.filter(outgoing_event__job_number__is_closed=False)
    send_data['submittals'] = Submittals.objects.filter(job_number__is_closed=False)
    subcontracts = []
    for x in Subcontracts.objects.filter(job_number__is_closed=False, is_closed=False):
        total_contract = "{:,}".format(int(x.total_contract_amount()))
        percent_complete = format(x.percent_complete(), ".0%")
        subcontracts.append({'id': x.id, 'po_number': x.po_number, 'subcontractor': x.subcontractor.company,
                             'total_contract': total_contract, 'percent_complete': percent_complete})
    send_data['subcontracts'] = subcontracts
    send_data['jobs'] = 'ALL'
    return render(request, "jobs_home.html", send_data)

def activate_sub_job(request,jobnumber):
    selected_job=Jobs.objects.get(job_number=jobnumber)
    if selected_job.is_painting_subbed:
        selected_job.is_painting_subbed = False
    else:
        selected_job.is_painting_subbed = True
    selected_job.save()
    return redirect('job_page', jobnumber=jobnumber)


@require_POST
def file_outlook_email_api(request):
    if not request.user.is_authenticated:
        return JsonResponse({"success": False, "error": "Log in to Trinity before filing email."}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"success": False, "error": "Invalid JSON payload."}, status=400)

    item_id = str(payload.get("item_id", "")).strip()
    job_number = str(payload.get("job_number", "")).strip().upper()

    if not item_id:
        return JsonResponse({"success": False, "error": "Missing Outlook item ID."}, status=400)
    if not job_number:
        return JsonResponse({"success": False, "error": "Missing job number."}, status=400)
    if not Jobs.objects.filter(job_number=job_number).exists():
        return JsonResponse({"success": False, "error": f"Job {job_number} was not found in Trinity."}, status=404)

    username = request.user.get_username()
    log_context = {
        "trinity_user": username,
        "item_id": item_id,
        "job_number": job_number,
        "timestamp": timezone.now().isoformat(),
    }

    try:
        result = copy_exchange_item_to_job_public_folder(item_id, job_number)
    except (ExchangeConfigError, ExchangeFolderNotFound) as exc:
        logger.warning("Outlook add-in email filing failed: %s", {**log_context, "error": str(exc)})
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    except Exception:
        logger.exception("Outlook add-in email filing failed: %s", log_context)
        return JsonResponse(
            {"success": False, "error": "The selected email could not be copied to Exchange."},
            status=500,
        )

    logger.info(
        "Outlook add-in email filing succeeded: %s",
        {
            **log_context,
            "destination_folder": result["folder_name"],
            "subject": result["subject"],
        },
    )
    return JsonResponse(
        {
            "success": True,
            "message": f"Filed to {result['folder_name']}: {result['subject']}",
            "destination_folder": result["folder_name"],
            "subject": result["subject"],
        }
    )


@login_required(login_url='/accounts/login')
def outlook_addin_taskpane(request):
    return render(request, "outlook_addin_taskpane.html")


def _addin_absolute_url(request, url_name):
    path = reverse(url_name)
    base_url = getattr(settings, "OUTLOOK_ADDIN_BASE_URL", None)
    if base_url:
        return base_url.rstrip("/") + path
    return request.build_absolute_uri(path)


def outlook_addin_manifest(request):
    return render(
        request,
        "outlook_addin_manifest.xml",
        {
            "taskpane_url": _addin_absolute_url(request, "outlook_addin_taskpane"),
            "icon_32_url": request.build_absolute_uri(settings.STATIC_URL + "images/favicon.png"),
            "icon_80_url": request.build_absolute_uri(settings.STATIC_URL + "images/favicon.png"),
        },
        content_type="application/xml",
    )


@login_required(login_url='/accounts/login')
def job_emails(request, jobnumber):
    selectedjob = get_object_or_404(Jobs, job_number=jobnumber)
    folder_name = ""
    emails = []
    limit = 50
    try:
        offset = max(int(request.GET.get("offset", "0")), 0)
    except ValueError:
        offset = 0
    has_next_page = False

    try:
        folder_name, emails, has_next_page = list_job_public_folder_emails(
            selectedjob.job_number,
            limit=limit,
            offset=offset,
        )
    except (ExchangeConfigError, ExchangeFolderNotFound) as exc:
        messages.error(request, str(exc))
    except Exception:
        logger.exception("Unexpected error loading Exchange emails for job %s", jobnumber)
        messages.error(request, "Emails could not be loaded from Exchange. Check the server logs for details.")

    email_date_start = None
    email_date_end = None
    if emails:
        email_dates = [email["datetime_received"] for email in emails if email["datetime_received"]]
        if email_dates:
            email_date_start = min(email_dates)
            email_date_end = max(email_dates)

    return render(
        request,
        "job_emails.html",
        {
            "job": selectedjob,
            "folder_name": folder_name,
            "emails": emails,
            "email_limit": limit,
            "email_offset": offset,
            "next_email_offset": offset + limit,
            "has_next_page": has_next_page,
            "email_date_start": email_date_start,
            "email_date_end": email_date_end,
        },
    )


@login_required(login_url='/accounts/login')
def job_email_detail(request, jobnumber):
    selectedjob = get_object_or_404(Jobs, job_number=jobnumber)
    item_id = request.GET.get("item_id", "")
    if not item_id:
        messages.error(request, "No email was selected.")
        return redirect("job_emails", jobnumber=jobnumber)

    try:
        folder_name, email = get_job_public_folder_email(jobnumber, item_id)
    except (ExchangeConfigError, ExchangeFolderNotFound) as exc:
        messages.error(request, str(exc))
        return redirect("job_emails", jobnumber=jobnumber)
    except Exception:
        logger.exception("Unexpected error loading Exchange email for job %s", jobnumber)
        messages.error(request, "The email could not be loaded from Exchange. Check the server logs for details.")
        return redirect("job_emails", jobnumber=jobnumber)

    return render(
        request,
        "job_email_detail.html",
        {"job": selectedjob, "folder_name": folder_name, "email": email},
    )


@login_required(login_url='/accounts/login')
def job_email_attachment(request, jobnumber):
    item_id = request.GET.get("item_id", "")
    attachment_id = request.GET.get("attachment_id", "")
    if not item_id or not attachment_id:
        messages.error(request, "Attachment could not be found.")
        return redirect("job_emails", jobnumber=jobnumber)

    try:
        attachment = get_job_public_folder_email_attachment(jobnumber, item_id, attachment_id)
    except Exception:
        logger.exception("Unexpected error loading Exchange email attachment for job %s", jobnumber)
        messages.error(request, "The attachment could not be loaded from Exchange.")
        return redirect("job_emails", jobnumber=jobnumber)

    response = HttpResponse(attachment["content"], content_type=attachment["content_type"])
    response["Content-Disposition"] = "attachment; filename*=UTF-8''" + urlquote(attachment["name"])
    return response


@login_required(login_url='/accounts/login')
def job_page(request, jobnumber):
    go_to_pickup = False
    selectedjob = Jobs.objects.get(job_number=jobnumber)
    send_data = {}
    client_ip = get_client_ip(request)
    can_open_server_folders = is_internal_ip(client_ip)
    job_folder_status = "closed jobs" if selectedjob.is_closed else "open jobs"
    mc_job_name = (selectedjob.job_name or "").rstrip().rstrip("*").rstrip()
    mc_job_folder_path = rf"\\gp2022\company\Jobs\{job_folder_status.title()}\{selectedjob.job_number} {mc_job_name}"
    lg_drawings_folder_path = os.path.join(mc_job_folder_path, "Plans")

    send_data["can_open_server_folders"] = can_open_server_folders
    if can_open_server_folders and os.path.exists(mc_job_folder_path):
        send_data["mc_job_folder_path"] = mc_job_folder_path
    if can_open_server_folders and os.path.exists(lg_drawings_folder_path):
        send_data["lg_drawings_folder_path"] = lg_drawings_folder_path

    if Email_Errors.objects.filter(user=request.user.first_name + " " + request.user.last_name).exists():
        send_data['error_message']= Email_Errors.objects.filter(user=request.user.first_name + " " + request.user.last_name).last().error
    Email_Errors.objects.filter(user=request.user.first_name + " " + request.user.last_name).delete()
    if PickupRequest.objects.filter(job_number=selectedjob, is_closed=False, confirmed=True).exists():
        pickup_request = PickupRequest.objects.get(job_number=selectedjob, is_closed=False, confirmed=True)
        send_data['pickup_exists'] = True
        if pickup_request.remove_trash:
            send_data['trash_pickup_requested'] = True
    if request.method == 'POST':
        if 'manhours_adjust' in request.POST:
            author = Employees.objects.get(user=request.user)
            if not request.POST['manhours_adjust'] == "":
                added_hours = int(request.POST['manhours_adjust'])
                if selectedjob.man_hours_budgeted:
                    new_hours = selectedjob.man_hours_budgeted + added_hours
                else:
                    new_hours = added_hours
                JobNotes.objects.create(job_number=selectedjob,
                                        note="Budget Hours Changed From " + str(selectedjob.man_hours_budgeted) + " To " + str(new_hours) + ". " + request.POST['manhours_note'],
                                        type="manhours_note", user=author, date=date.today())
                selectedjob.man_hours_budgeted = new_hours
                selectedjob.save()
            else:
                JobNotes.objects.create(job_number=selectedjob,
                                        note="No Change to Hours. " + request.POST['manhours_note'],
                                        type="manhours_note", user=author, date=date.today())

        if 'add_competent_person' in request.POST:
            selected_competent_person_id = request.POST['add_competent_person']
            selected_competent_person = Employees.objects.get(id=selected_competent_person_id)
            if not Competent_Persons.objects.filter(employee=selected_competent_person,job=selectedjob).exists():
                Competent_Persons.objects.create(employee=selected_competent_person,job=selectedjob,date=date.today())
                message = "Competent Person " + selected_competent_person.first_name + " " + selected_competent_person.last_name + " has been assigned to " + selectedjob.job_name
                recipients = ["skip@gerloffpainting.com","bridgette@gerloffpainting.com"]
                if selectedjob.superintendent:
                    if selectedjob.superintendent.email:
                        recipients.append(selectedjob.superintendent.email)
                    else:
                        recipients.append("victor@gerloffpainting.com")
                else:
                    recipients.append("victor@gerloffpainting.com")
                check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
                sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
                try:
                    Email.sendEmail("Competent Person Assigned", message, recipients, False,sender)
                    send_data['error_message'] = "Email announcing competent person was successfully sent. "
                except:
                    send_data['error_message'] = "ERROR! Your Email announcing competent person was NOT sent. Please tell the super. "
        if 'safety_packet' in request.POST:
            if 'safety_packet_sent' in request.POST:
                selectedjob.has_safety_packet_been_sent = True
            else:
                selectedjob.has_safety_packet_been_sent = False
            selectedjob.save()
        if 'undo_redo' in request.POST:
            selectedEmployeeIds = request.POST.getlist('undo_redo')
            EmployeeJob.objects.filter(job=jobnumber).delete()
            for id in selectedEmployeeIds:
                employee = Employees.objects.get(id=id)
                newSelectedEmployee = EmployeeJob.objects.create(employee=employee, job=selectedjob)
                newSelectedEmployee.save()
        if 'start_date' in request.POST:
            return redirect('job_page', jobnumber=jobnumber)
        if 'select_rental' in request.POST:
            selected_rental = Rentals.objects.get(id=request.POST['select_rental'])
            selected_rental.requested_off_rent = True
            selected_rental.save()
            RentalNotes.objects.create(rental=selected_rental, date=date.today(),
                                       user=Employees.objects.get(user=request.user),
                                       note="Please call off-rent. " + request.POST['off_rent_note'])
            message = "Please call off this rental. " + selected_rental.item + ". From Job -" + selected_rental.job_number.job_name + "\n " + \
                      request.POST['off_rent_note']
            check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
            try:
                Email.sendEmail("Call Off Rent", message, ["warehouse@gerloffpainting.com"], False,sender)
                send_data['error_message'] = "Email requesting off rent was successfully sent. "
            except:
                send_data['error_message'] = "ERROR! Your Email requesting off rent was NOT sent. Please call the warehouse. "
        if 'select_status' in request.POST:
            if request.POST['select_status'] == 'nothing_done':
                message = "Labor is not done."
                if selectedjob.is_labor_done == True:
                    check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
                    sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
                    try:
                        Email.sendEmail("Labor not done - " + selectedjob.job_number + " " + selectedjob.job_name,
                                        "Per " + request.user.first_name + " " + request.user.last_name + "- Labor is not done. Please make sure to Un-Click the LABOR DONE box in management console. " +
                                        request.POST['closed_note'],
                                        ['bridgette@gerloffpainting.com',
                                         'victor@gerloffpainting.com'], False,sender)
                        send_data['error_message'] = "Email about labor not done was successfully sent. "
                    except:
                        send_data['error_message'] = "ERROR! Email about labor not done was NOT sent. Please call the office."
                selectedjob.labor_done_Date = None
                selectedjob.is_waiting_for_punchlist = False
                selectedjob.is_labor_done = False
            if request.POST['select_status'] == 'waiting_for_punchlist':
                message = "Waiting for punchlist."
                selectedjob.labor_done_Date = None
                selectedjob.is_waiting_for_punchlist = True
                selectedjob.is_labor_done = False
                selectedjob.save()
                if Inventory.objects.filter(job_number=selectedjob, is_closed=False):
                    if PickupRequest.objects.filter(job_number=selectedjob, is_closed=False,
                                                    all_items=True).exists():
                        go_to_pickup = False
                    else:
                        go_to_pickup = True
            if request.POST['select_status'] == 'done_done':
                message = "Labor is 100% done."
                open_changeorders = ChangeOrders.objects.filter(
                    job_number=selectedjob,
                    is_closed=False,
                    is_approved_to_bill=False,
                )
                email_message =  f"Per {request.user.first_name} {request.user.last_name} Labor is 100% Done. Please make sure to Click the Labor Done button in Management Console. {request.POST['closed_note']}"
                email_message += f"\n\n"
                email_message += f"There are {open_changeorders.count()} Open Change Orders:"
                email_message += f"\n\n"
                for x in open_changeorders:
                    if x.price:
                        email_message += f"COP# {x.cop_number} {x.description} - {x.status()} - ${x.price}"
                    else:
                        email_message += f"COP# {x.cop_number} {x.description} - {x.status()}"
                    email_message += f"\n\n"
                try:
                    check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
                    sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
                    Email.sendEmail("Labor Done - " + selectedjob.job_number + " " + selectedjob.job_name,
                                    email_message,
                                    ['admin2@gerloffpainting.com',
                                     'bridgette@gerloffpainting.com',
                                     'victor@gerloffpainting.com'], False,sender)
                    send_data['error_message'] = "Labor Complete Email was successfully sent. "
                except:
                    send_data['error_message'] = "ERROR! Your email about job being complete was NOT sent.  Please call the office. "
                selectedjob.labor_done_Date = date.today()
                selectedjob.is_waiting_for_punchlist = True
                selectedjob.is_labor_done = True
                selectedjob.save()
                if Inventory.objects.filter(job_number=selectedjob, is_closed=False):
                    if PickupRequest.objects.filter(job_number=selectedjob, is_closed=False,
                                                    all_items=True).exists():
                        go_to_pickup = False
                    else:
                        go_to_pickup = True
            selectedjob.save()
            JobNotes.objects.create(job_number=selectedjob,
                                    note=message + " " + request.POST['closed_note'], type="employee_note",
                                    user=Employees.objects.get(user=request.user), date=date.today())

        if 'add_note' in request.POST:
            JobNotes.objects.create(job_number=selectedjob,
                                    note=request.POST['add_note'], type="employee_note",
                                    user=Employees.objects.get(user=request.user), date=date.today())
            send_data['notes_open_button'] = True
        if 'submit_pm' in request.POST:
            if request.POST['select_pm'] == 'add_new':
                selectedjob.client_Pm = ClientEmployees.objects.create(id=selectedjob.client,
                                                                       name=request.POST['new_pm'],
                                                                       phone=request.POST['new_pm_phone'],
                                                                       email=request.POST['new_pm_email'])
                selectedjob.save()
            else:
                selectedjob.client_Pm = ClientEmployees.objects.get(person_pk=request.POST['select_pm'])
                selectedjob.save()
                selectedjob.client_Pm.email = request.POST['pm_email']
                selectedjob.client_Pm.phone = request.POST['pm_phone']
                selectedjob.client_Pm.name = request.POST['pm_name']
                selectedjob.client_Pm.save()
        if 'submit_super' in request.POST:
            if request.POST['select_super'] == 'add_new':
                selectedjob.client_Super = ClientEmployees.objects.create(id=selectedjob.client,
                                                                          name=request.POST['new_super'],
                                                                          phone=request.POST['new_super_phone'],
                                                                          email=request.POST['new_super_email'])
                selectedjob.save()
            elif request.POST['select_super'] != 'not_sure':
                selectedjob.client_Super = ClientEmployees.objects.get(person_pk=request.POST['select_super'])
                selectedjob.save()
                selectedjob.client_Super.email = request.POST['super_email']
                selectedjob.client_Super.phone = request.POST['super_phone']
                selectedjob.client_Super.save()
            elif selectedjob.client_Super:
                selectedjob.client_Super = None
                selectedjob.save()
        if 'submit_client' in request.POST:
            selectedjob.client.bid_email = request.POST['client_bid_email']
            selectedjob.client.phone = request.POST['client_phone']
            selectedjob.save()
    send_data['client_employees'] = ClientEmployees.objects.filter(id=selectedjob.client,is_active=True).order_by('name')
    send_data['job'] = selectedjob
    if selectedjob.labor_done_Date:
        short_year = selectedjob.labor_done_Date.strftime("%y")
        short_mth = selectedjob.labor_done_Date.strftime("%m")
        short_day = selectedjob.labor_done_Date.strftime("%d")
        send_data['labor_done_date'] = short_mth + "-" + short_day + "-" + short_year
    if selectedjob.current_contract_amount() != 0:
        # contract_amount = int(selectedjob.current_contract_amount())
        contract_amount = selectedjob.current_contract_amount()
        contract_amount = ('{:,}'.format(contract_amount))
    else:
        contract_amount = "T&M"
    send_data['contract_amount'] = contract_amount
    if selectedjob.contract_amount:
        send_data['orig_contract_amount'] = ('{:,}'.format(selectedjob.contract_amount))
    else:
        send_data['orig_contract_amount'] = None
    send_data['pending_count'] = selectedjob.count_pending_changes() #used in header
    send_data['count_approved_changes'] = selectedjob.count_approved_changes() #used in header
    send_data['pending_co_amount'] = ('{:,}'.format(selectedjob.pending_co_amount()))#used in header
    send_data['approved_co_amount'] = ('{:,}'.format(selectedjob.approved_co_amount()))#used in header
    #reorganize this into two sections, pending tickets and change orders not approved

    tickets_not_done = ChangeOrders.objects.filter(job_number=selectedjob, is_t_and_m=True,
                                                   is_ticket_signed=False,is_closed=False).order_by('id')
    send_data['tickets_not_done'] = tickets_not_done
    send_data['tickets_not_done_count'] = tickets_not_done.count()
    open_changeorders = ChangeOrders.objects.filter(job_number=selectedjob, is_approved_to_bill = False,is_closed=False).order_by('id')
    send_data['open_changeorders'] = open_changeorders
    send_data['open_changeorders_count'] = open_changeorders.count()

    send_data['equipments'] = Inventory.objects.filter(job_number=selectedjob, is_closed=False).order_by(
        'inventory_type')
    send_data['equipments_count'] = Inventory.objects.filter(job_number=selectedjob, is_closed=False).order_by(
        'inventory_type').count()
    send_data['rentals'] = Rentals.objects.filter(job_number=selectedjob, off_rent_number__isnull=True, is_closed=False)
    send_data['rentals_count'] = Rentals.objects.filter(job_number=selectedjob, off_rent_number__isnull=True, is_closed=False).count()
    send_data['formals'] = selectedjob.formals()
    if Inventory.objects.filter(job_number=selectedjob, is_closed=False).order_by('inventory_type').exists():
        send_data['has_equipment'] = True
    if Rentals.objects.filter(job_number=selectedjob, off_rent_number__isnull=True).exists():
        send_data['has_rentals'] = True

    approved_items = []
    unapproved_items = []

    for item in SubmittalItems.objects.filter(
            job_number=selectedjob,
            is_no_longer_used=False
    ).order_by("description"):

        approvals = SubmittalApprovals.objects.filter(
            submittalitem=item
        ).select_related(
            "submittal"
        ).order_by("id")

        linked_approvals = approvals.filter(
            submittal__isnull=False
        )

        unlinked_approvals = approvals.filter(
            submittal__isnull=True
        )

        pending_linked_approvals = linked_approvals.filter(
            is_approved__isnull=True
        )

        approved_linked_approvals = linked_approvals.filter(
            is_approved=True
        )

        # =========================
        # UNAPPROVED / PENDING ITEMS
        # =========================
        if not linked_approvals.exists() or unlinked_approvals.exists() or pending_linked_approvals.exists():

            approval = None

            if unlinked_approvals.exists():
                approval = unlinked_approvals.last()
            elif pending_linked_approvals.exists():
                approval = pending_linked_approvals.last()

            description_parts = [item.description or ""]

            if approval and approval.item_notes:
                description_parts.append(approval.item_notes)

            notes = item.notes or ""

            if approval and approval.submittal is None and linked_approvals.exists():
                notes = f"Previously Submitted. {notes}".strip()

            unapproved_items.append({
                "item": item,
                "approval": approval,
                "description": " - ".join(description_parts).strip(" -"),
                "notes": notes,
            })

        # =========================
        # APPROVED ITEMS
        # =========================
        elif approved_linked_approvals.exists():
            approval = approved_linked_approvals.last()

            description_parts = [item.description or ""]

            if approval.item_notes:
                description_parts.append(approval.item_notes)

            notes_parts = []

            if item.notes:
                notes_parts.append(item.notes)

            if approval.notes:
                notes_parts.append(f"reviewer notes: {approval.notes}")

            approved_items.append({
                "item": item,
                "approval": approval,
                "description": " - ".join(description_parts).strip(" -"),
                "notes": " | ".join(notes_parts),
                "submittal_number": approval.submittal.submittal_number if approval.submittal else "",
            })


    send_data['approved_items'] = approved_items
    send_data['unapproved_items'] = unapproved_items
    send_data['approved_items_count'] = len(approved_items)
    send_data['unapproved_items_count'] = len(unapproved_items)
    subcontracts = []
    for x in Subcontracts.objects.filter(job_number=selectedjob):
        total_contract = "{:,}".format(int(x.total_contract_amount()))
        percent_complete = format(x.percent_complete(), ".0%")
        subcontracts.append({'id': x.id, 'po_number': x.po_number, 'subcontract':x,'subcontractor': x.subcontractor.company,
                             'total_contract': total_contract, 'percent_complete': percent_complete})
    send_data['subcontracts'] = subcontracts
    send_data['subcontracts_count'] = len(subcontracts)
    all_notes = JobNotesFilter(request.GET, queryset=JobNotes.objects.filter(job_number=selectedjob))
    send_data['all_notes'] = all_notes
    send_data['filtered_notes'] = all_notes.qs
    send_data['has_filter'] = any(field in request.GET for field in set(all_notes.get_fields()))
    if request.method == 'GET':
        made_already = False
        if 'admin' in request.GET:
            send_data['notes_open_button'] = True
            notes = JobNotes.objects.filter(job_number=selectedjob,
                                            type="auto_booking_note") | JobNotes.objects.filter(
                job_number=selectedjob, type="auto_misc_note")
            made_already = True
            send_data['admin'] = 'admin'
            send_data['notes_open_button'] = True
        if 'start' in request.GET:
            send_data['notes_open_button'] = True
            send_data['start'] = 'start'
            if made_already == False:
                notes = JobNotes.objects.filter(job_number=selectedjob, type="auto_start_date_note")
                made_already = True
            else:
                notes = notes | JobNotes.objects.filter(job_number=selectedjob, type="auto_start_date_note")
                made_already = True
        if 'field' in request.GET:
            send_data['notes_open_button'] = True
            send_data['field'] = 'field'
            if made_already == False:
                notes = JobNotes.objects.filter(job_number=selectedjob,
                                                type="employee_note") | JobNotes.objects.filter(
                    job_number=selectedjob, type="daily_report")
                made_already = True
            else:
                notes = notes | JobNotes.objects.filter(job_number=selectedjob,
                                                        type="employee_note") | JobNotes.objects.filter(
                    job_number=selectedjob, type="daily_report")
                made_already = True
        if 'change_order' in request.GET:
            send_data['notes_open_button'] = True
            send_data['change_order'] = 'change_order'
            if made_already == False:
                notes = JobNotes.objects.filter(job_number=selectedjob, type="auto_co_note")
                made_already = True
            else:
                notes = notes | JobNotes.objects.filter(job_number=selectedjob, type="auto_co_note")
                made_already = True
        if 'submittal' in request.GET:
            send_data['notes_open_button'] = True
            send_data['submittal'] = 'submittal'
            if made_already == False:
                notes = JobNotes.objects.filter(job_number=selectedjob, type="auto_submittal_note")
                made_already = True
            else:
                notes = notes | JobNotes.objects.filter(job_number=selectedjob, type="auto_submittal_note")
                made_already = True
        if made_already == False:
            notes = JobNotes.objects.filter(job_number=selectedjob)
    else:
        notes = JobNotes.objects.filter(job_number=selectedjob)
    send_data['notes'] = notes.order_by('date')
    send_data['supers'] = Employees.objects.filter(job_title__description="Superintendent", active=True)
    send_data['estimator_pm_employees'] = Employees.objects.exclude(
        job_title__description="Painter"
    ).order_by("first_name", "last_name")
    send_data['man_hours_budgeted'] = selectedjob.man_hours_budgeted
    send_data['man_hours_used'] = selectedjob.hours_to_date()
    send_data['manhours_notes'] = JobNotes.objects.filter(job_number=selectedjob, type="manhours_note")

    wallcoverings = Wallcovering.objects.filter(
        job_number=selectedjob
    ).select_related(
        "job_number",
        "vendor"
    ).order_by(
        "code",
        "pattern"
    )

    wallcovering_list = []

    for wc in wallcoverings:
        wc.change_order_badge_text = ""
        wc.change_order_badge_class = ""
        wc.order_approval_badge_text = ""
        wc.order_approval_badge_class = ""

        has_pending_order_approval = Pending_Orders.objects.filter(
            pending_order_items__link_to_wallcovering=wc,
            date_approved__isnull=True,
            is_ordered=False
        ).exists()

        has_approved_pending_order = Pending_Orders.objects.filter(
            pending_order_items__link_to_wallcovering=wc,
            date_approved__isnull=False,
            is_ordered=False
        ).exists()

        if has_approved_pending_order:
            wc.order_approval_badge_text = "Pending Order Approved!"
            wc.order_approval_badge_class = "badge badge-primary ml-1"
        elif has_pending_order_approval:
            wc.order_approval_badge_text = "Order Approval Required"
            wc.order_approval_badge_class = "badge badge-primary ml-1"

        attention_cop_items = (
            Wallcovering_Change_Orders.objects
            .filter(
                wallcovering=wc
            )
            .filter(
                Q(is_ordered=False) |
                Q(change_order__is_approved=False)
            )
            .select_related("change_order")
            .order_by("change_order__cop_number", "id")
        )

        attention_count = attention_cop_items.count()

        if attention_count > 1:
            wc.change_order_badge_text = "Multiple COPs"
            wc.change_order_badge_class = "badge badge-danger ml-1"

        elif attention_count == 1:
            cop_link = attention_cop_items.first()
            cop = cop_link.change_order
            cop_number = cop.cop_number

            if cop_link.is_ordered and not cop.is_approved:
                wc.change_order_badge_text = f"COP{cop_number} - Ordered, Not Approved"
                wc.change_order_badge_class = "badge badge-danger ml-1"

            elif not cop_link.is_ordered and not cop.is_approved:
                wc.change_order_badge_text = f"COP{cop_number} Not Approved"
                wc.change_order_badge_class = "badge badge-danger ml-1"

            elif not cop_link.is_ordered and cop.is_approved:
                wc.change_order_badge_text = f"COP{cop_number} Not Ordered"
                wc.change_order_badge_class = "badge badge-danger ml-1"

        wc.subcontractor_names = list(
            SubcontractItems.objects
            .filter(wallcovering_id=wc)
            .select_related("subcontract__subcontractor")
            .values_list("subcontract__subcontractor__company", flat=True)
            .distinct()
        )

        wallcovering_list.append(wc)

    send_data["wallcoverings"] = wallcovering_list
    send_data["wallcovering_count"] = len(wallcovering_list)

    if go_to_pickup:
        return redirect('request_pickup', jobnumber=selectedjob.job_number, item='ALL', pickup='ALL', status='ALL')
    else:
        employees = Employees.objects.filter(job_title__description="Painter", active=True)
        filteredEmployees = []
        selectedEmployees = EmployeeJob.objects.filter(job=selectedjob.job_number)
        for employee in employees:
            found = False
            for selectedEmployee in selectedEmployees:
                if selectedEmployee.employee.id == employee.id:
                    found = True
            if found == False:
                filteredEmployees.append(employee)
        send_data['employees'] = filteredEmployees
        send_data['selectedEmployees'] = selectedEmployees
        send_data['painters'] = Employees.objects.filter(job_title__description="Painter",active=True)
        send_data['competent_persons'] = Competent_Persons.objects.filter(job=selectedjob)
        send_data['can_view_pm_tasks'] = Employees.objects.filter(user=request.user).exists()
        if send_data['can_view_pm_tasks']:
            send_data['pm_tasks_expanded'] = request.GET.get('pm_tasks') == '1'
            send_data['show_completed_pm_tasks'] = request.GET.get('pm_tasks_completed') == '1'
            if not selectedjob.is_closed:
                send_data['assignment_employees'] = (
                    send_data['estimator_pm_employees']
                    .filter(active=True)
                    .order_by('last_name', 'first_name')
                )
            open_pm_tasks = (
                selectedjob.pm_tasks
                .filter(date_completed__isnull=True)
                .select_related('assigned_employee', 'job')
                .prefetch_related('notes__employee')
                .order_by(F('due_date').asc(nulls_last=True), 'id')
            )
            completed_pm_tasks = (
                selectedjob.pm_tasks
                .filter(date_completed__isnull=False)
                .select_related('assigned_employee', 'job')
                .prefetch_related('notes__employee')
                .order_by('-date_completed', '-id')
            )
            send_data['open_pm_tasks'] = open_pm_tasks
            send_data['completed_pm_tasks'] = completed_pm_tasks
        send_data['safety_inspections'] = (
            JobsiteSafetyInspection.objects
            .filter(job=selectedjob)
            .select_related('job', 'inspector')
            .order_by('-inspection_date')[:50]
        )
        return render(request, 'job_page.html', send_data)


@login_required(login_url='/accounts/login')
def book_new_job(request):
    allclients = Clients.objects.order_by('company')
    estimators = Employees.objects.exclude(job_title__description='Painter')
    superintendents = Employees.objects.filter(job_title__description='Superintendent',active=True)
    pms = ClientEmployees.objects.values('name', 'id', 'person_pk')
    prices_json = json.dumps(list(pms), cls=DjangoJSONEncoder)

    return render(request, 'book_new_job.html',
                  {'data': prices_json, 'allclients': allclients, 'superintendents': superintendents,
                   'estimators': estimators})


@login_required(login_url='/accounts/login')
def register(request):
    if request.method == 'POST':
        checklist = []
        if request.POST['job_number'] == "":
            if JobNumbers.objects.latest("id").number == "9990":
                new_letter = chr(ord(JobNumbers.objects.latest("id").letter) + 1)
                new_job_number = JobNumbers.objects.create(letter=new_letter, number="0010")
                job_number = new_job_number.letter + new_job_number.number
            else:
                new_number = int(JobNumbers.objects.latest("id").number) + 10
                new_number_convert = str(new_number)
                if new_number < 100:
                    new_job_number = JobNumbers.objects.create(letter=JobNumbers.objects.latest("id").letter,
                                                               number="00" + new_number_convert)
                elif new_number < 1000:
                    new_job_number = JobNumbers.objects.create(letter=JobNumbers.objects.latest("id").letter,
                                                               number="0" + new_number_convert)
                else:
                    new_job_number = JobNumbers.objects.create(letter=JobNumbers.objects.latest("id").letter,
                                                               number=new_number_convert)
                new_job_number.save()
                job_number = new_job_number.letter + new_job_number.number
        else:
            job_number = request.POST['job_number']
        if request.POST['select_company'] == 'add_new':
            client = Clients.objects.create(company=request.POST['new_client'],
                                            bid_email=request.POST['new_client_bid_email'],
                                            phone=request.POST['new_client_phone'])

        else:
            client = Clients.objects.get(id=request.POST['select_company'])

        if request.POST['select_pm'] == 'use_below':
            client_pm = ClientEmployees.objects.create(id=client, name=request.POST['new_pm'],
                                                       phone=request.POST['new_pm_phone'],
                                                       email=request.POST['new_pm_email'])

        else:
            client_pm = ClientEmployees.objects.get(person_pk=request.POST['select_pm'])

        job = Jobs.objects.create(job_number=job_number, job_name=request.POST['job_name'],
                                  address=request.POST['address'], city=request.POST['city'],
                                  state=request.POST['state'],
                                  contract_status=request.POST['contract_status'],
                                  insurance_status=request.POST['insurance_status'], client=client, client_Pm=client_pm,
                                  start_date=request.POST['start_date'],
                                  status="Open", booked_date=date.today(),
                                  booked_by=request.user.first_name + " " + request.user.last_name,
                                  estimator=Employees.objects.get(id=request.POST['select_gpestimator']),
                                  notes=request.POST['email_job_note'], po_number=request.POST['po_number'])

        if request.POST['select_super'] == 'not_sure':
            checklist.append("get superintendent info")
        elif request.POST['select_super'] == 'use_below':
            job.client_Super = ClientEmployees.objects.create(id=client, name=request.POST['new_super'],
                                                              phone=request.POST['new_super_phone'],
                                                              email=request.POST['new_super_email'])

        else:
            job.client_Super = ClientEmployees.objects.get(person_pk=request.POST['select_super'])
        if request.POST['spray_scale'] != "": job.spray_scale = request.POST['spray_scale']
        if request.POST['brush_role'] != "": job.brush_role = request.POST['brush_role']
        if request.POST['t_m_nte_amount'] != "": job.t_m_nte_amount = request.POST['t_m_nte_amount']
        if request.POST['select_gpsuper'] != "not_sure": job.superintendent = Employees.objects.get(
            id=request.POST['select_gpsuper'])
        # add email message request.POST['email_job_note']
        if request.POST['contract_amount'] != "": contract_amount = request.POST['contract_amount']
        if request.POST['painting_budget'] != "": painting_budget = request.POST['painting_budget']
        if request.POST['wallcovering_budget'] != "": wallcovering_budget = request.POST['wallcovering_budget']
        if 'is_t_m_job' in request.POST: job.is_t_m_job = True
        if 'on_base2' in request.POST: job.is_on_base = True
        if 'is_wage_rate' in request.POST: job.is_wage_scale = True
        if 'is_bonded' in request.POST: job.is_bonded = True
        if 'has_special_paint' in request.POST: job.special_paint_needed = True
        if 'has_paint' in request.POST: job.has_paint = True
        if 'has_wallcovering' in request.POST: job.has_wallcovering = True
        if 'has_submittals' in request.POST:  job.submittals_needed = True
        job.start_date_checked = date.today()
        job.save()
        JobNotes.objects.create(job_number=job,
                                note="Start Date at Booking: " + job.start_date + " " + request.POST['date_note'],
                                type="auto_start_date_note", date=date.today(),
                                user=Employees.objects.get(user=request.user))
        JobNotes.objects.create(job_number=job,
                                note="New Job Booked By: " + request.user.first_name + " " + request.user.last_name + ": " +
                                     request.POST['email_job_note'],
                                type="auto_booking_note", date=date.today(),
                                user=Employees.objects.get(user=request.user))
        email_body = "New Job Booked \n" + job.job_number + "\n" + job.job_name + "\n" + job.client.company
        try:
            check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
            Email.sendEmail("New Job - " + job.job_name, email_body, ['joe@gerloffpainting.com'], False,sender)
            success = True
        except:
            success = False
        job.save()
        # for x in checklist:
        #     checklist = Checklist(job_number=job_number, checklist_item=x, category="PM")
        #     checklist.save();
        response = redirect('/')
        return response


@login_required(login_url='/accounts/login')
class Checklist(models.Model): #as of 1/20/2026 joe doesnt think this is used
    id = models.BigAutoField(primary_key=True)
    category = models.CharField(null=True, max_length=1000)
    checklist_item = models.CharField(null=True, max_length=2000)
    is_closed = models.BooleanField(default=False)
    job_number = models.ForeignKey(Jobs, on_delete=models.PROTECT)
    notes = models.CharField(null=True, max_length=2500)
    job_start_date_from_schedule = models.DateField(null=True, blank=True)
    cop = models.BooleanField(default=False)
    cop_amount = models.DecimalField(
        max_digits=6, decimal_places=2, blank=True, null=True)
    cop_sent_date = models.DateField(null=True, blank=True)
    cop_number = models.IntegerField(default=0)
    is_ewt = models.BooleanField(default=False)
    ewt_date = models.DateField(null=True, blank=True)
    is_submittal = models.BooleanField(default=False)
    submittal_number = models.IntegerField(default=0)
    submittal_description = models.CharField(null=True, max_length=2000)
    submittal_date_sent = models.DateField(null=True, blank=True)
    wallcovering_order_date = models.DateField(null=True, blank=True)
    assigned = models.CharField(null=True, max_length=2000)

    def __str__(self):
        return f"{self.job_number} {self.checklist_item}"

def get_work_day(time_raw):
    """
    Determine the work day (date only) for this entry.
    Prefer start date; fall back to end date.
    """
    if time_raw:
        return parse_date(time_raw).date()
    if end_raw:
        return parse_date(end_raw).date()
    return None


def clockshark_job_name_variants(value):
    normalized = str(value or "").strip().rstrip("*").rstrip()
    if not normalized:
        return []

    return [
        normalized,
        f"{normalized} *",
        f"{normalized}*",
    ]


def find_clockshark_job(job_name):
    name_variants = clockshark_job_name_variants(job_name)

    for name_variant in name_variants:
        job = Jobs.objects.filter(job_name=name_variant).first()
        if job:
            return job

    for name_variant in name_variants:
        mapping = ClockSharkJobMap.objects.filter(
            clockshark_job_name=name_variant
        ).select_related("job").first()
        if mapping:
            return mapping.job

    return None


@csrf_exempt
def clockshark_webhook(request):
    if request.headers.get("X-ZAPIER-SECRET") != settings.ZAPIER_SECRET:
        return JsonResponse({"error": "Unauthorized"}, status=401)

    if request.method != "POST":
        return JsonResponse({"error": "Invalid method"}, status=405)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    success=False
    employee_first_name = payload.get("employee_first_name")
    employee_last_name = payload.get("employee_last_name")
    job_name = payload.get("job_name")
    start_raw = payload.get("start")   # may be missing on clock-out
    end_raw = payload.get("end")       # should exist on clock-out
    clock_in_time = parse_date(start_raw) if start_raw else None
    clock_out_time = parse_date(end_raw) if end_raw else None
    if job_name:
        job_name = str(job_name).strip().rstrip("*").rstrip()

    # Normalize to timezone-aware if needed (dateutil sometimes returns naive)
    if clock_in_time and timezone.is_naive(clock_in_time):
        #clock_in_time = timezone.make_aware(clock_in_time, timezone.get_current_timezone())
        clock_in_time = timezone.make_aware(
            clock_in_time,
            timezone.utc
        )
    if clock_out_time and timezone.is_naive(clock_out_time):
        #clock_out_time = timezone.make_aware(clock_out_time, timezone.get_current_timezone())
        clock_out_time = timezone.make_aware(
            clock_out_time,
            timezone.utc
        )
    if clock_in_time:
        work_day = parse_date(start_raw).date()
    if clock_out_time:
        work_day = parse_date(end_raw).date()

    clockshark_id = f"{employee_first_name}|{employee_last_name}|{job_name}|{work_day}"
    job = find_clockshark_job(job_name)

    # ---- Case A: CLOCK IN event (has start, no end) ----
    if clock_in_time:
        if ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=False,clock_in__isnull=True).exists():
            ClockSharkErrors.objects.create(clockshark_id=clockshark_id,job_name=job_name,employee_first_name=employee_first_name,employee_last_name=employee_last_name,work_day=work_day,clock_in=clock_in_time, error="already an entry with a clock out time, without a clock in time")
            entry = ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=False,clock_in__isnull=True).first()
            ClockSharkErrors.objects.create(clockshark_id=entry.clockshark_id, job_name=entry.job_name,
                                            employee_first_name=entry.employee_first_name,
                                            employee_last_name=entry.employee_last_name, work_day=entry.work_day,
                                            clock_out=entry.clock_out,
                                            error="no clock in time")
            entry.delete()
            return JsonResponse({"status": "already an entry with clock out time, no clock in time"})
        elif ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=True,clock_in__isnull=False).exists():
            ClockSharkErrors.objects.create(clockshark_id=clockshark_id,job_name=job_name,employee_first_name=employee_first_name,employee_last_name=employee_last_name,work_day=work_day,clock_in=clock_in_time, error="already an entry with a clock-in time, without a clock out time")
            entry = ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=True,clock_in__isnull=False).first()
            ClockSharkErrors.objects.create(clockshark_id=clockshark_id, job_name=job_name,
                                            employee_first_name=employee_first_name,
                                            employee_last_name=employee_last_name, work_day=work_day,
                                            clock_in=entry.clock_in,
                                            error="another clock-in came in, before a clock out time")
            entry.delete()
            return JsonResponse({"status": "another clock-in came in, before a clock out time"})
        else:
            if not job:
                if not job_name=="Gerloff Painting Inc" or job_name == "Vacation" or job_name == "Requested Day Off":
                    ClockSharkErrors.objects.create(clockshark_id=clockshark_id, job_name=job_name,
                                                    employee_first_name=employee_first_name,
                                                    employee_last_name=employee_last_name, work_day=work_day,
                                                    clock_out=clock_out_time,
                                                    error="can't find job")
                ClockSharkTimeEntry.objects.create(clockshark_id=clockshark_id, job_name=job_name,
                                               employee_first_name=employee_first_name,
                                               employee_last_name=employee_last_name, work_day=work_day,
                                               clock_in=clock_in_time)
                if not job_name == "Gerloff Painting Inc" or job_name == "Vacation" or job_name == "Requested Day Off":
                    return JsonResponse({"status": "success. but couldn't find job"})
                return JsonResponse({"status": "success"})

            #ClockSharkTimeEntry.objects.create(clockshark_id=clockshark_id,job_name=job_name,employee_first_name=employee_first_name,employee_last_name=employee_last_name,work_day=work_day,clock_in=clock_in_time,job=job)
            if job:
                ClockSharkTimeEntry.objects.create(clockshark_id=clockshark_id, job_name=job_name,
                                                   employee_first_name=employee_first_name,
                                                   employee_last_name=employee_last_name, work_day=work_day,
                                                   clock_in=clock_in_time, job=job)
                if not job.is_active:
                    if not JobNotes.objects.filter(job_number=job, note__contains="Changed Status to Active").exists():
                        job.is_active = True
                        job.save()
                        JobNotes.objects.create(job_number=job, note="Changed Status to Active From Clock Shark Import",
                                                type="auto_start_date_note", user=Employees.objects.filter().first(), date=date.today())
                return JsonResponse({"status": "clock_in_saved"})


    # ---- Case B: CLOCK OUT event  ----
    if clock_out_time:
        if ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=False, clock_in__isnull=True).exists():
            ClockSharkErrors.objects.create(clockshark_id=clockshark_id,job_name=job_name, employee_first_name=employee_first_name,
                                            employee_last_name=employee_last_name, work_day=work_day,
                                            clock_out=clock_out_time,
                                            error="already an entry with a clock-out time, without a clock in time")
            entry = ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_out__isnull=False, clock_in__isnull=True).first()
            ClockSharkErrors.objects.create(clockshark_id=clockshark_id,job_name=job_name, employee_first_name=employee_first_name,
                                            employee_last_name=employee_last_name, work_day=work_day,
                                            clock_out=entry.clock_out,
                                            error="no clock in time")
            entry.delete()
            return JsonResponse({"status": "no clock in before clock out"})
        else:
            if ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id,clock_in__isnull=False,clock_out__isnull=True).exists():
                entry = ClockSharkTimeEntry.objects.filter(clockshark_id=clockshark_id, clock_in__isnull=False,clock_out__isnull=True).first()
                if clock_out_time > entry.clock_in:
                    entry.clock_out = clock_out_time
                    entry.save()
                    success=True
                else:
                    ClockSharkErrors.objects.create(job_name=job_name, employee_first_name=employee_first_name,
                                                    employee_last_name=employee_last_name, work_day=work_day,
                                                    clock_out=clock_out_time,
                                                    error="clock out time is less than clock in time")
                    return JsonResponse({"status": "clock out time is less than clock in time"})
            else:
                ClockSharkErrors.objects.create(job_name=job_name, employee_first_name=employee_first_name,
                                                employee_last_name=employee_last_name, work_day=work_day,
                                                clock_out=clock_out_time,
                                                error="couldn't find a clock in time")
                return JsonResponse({"status": "couldn't find a clock in time"})



        # Compute hours from the stored clock_in
        if success:
            delta = clock_out_time - entry.clock_in
            hours = Decimal(delta.total_seconds() / 3600).quantize(Decimal("0.01"))
            if hours >= Decimal("6.00"):
                hours -= Decimal("0.50")
                entry.lunch = Decimal("30.00")
            entry.hours = hours
            entry.save()
            return JsonResponse({"status": "clock_out_updated", "hours": str(hours)})

    return JsonResponse({"status": "ignored"})

@login_required
def new_jobsite_safety_inspection(request):
    inspector = Employees.objects.filter(user=request.user).first()

    if request.method == "POST":
        form = JobsiteSafetyInspectionForm(request.POST)
        if form.is_valid():
            inspection = form.save(commit=False)
            inspection.inspector = inspector

            # Enforce comments if any item is Unsatisfactory
            if inspection.has_unsafe_conditions() and not form.cleaned_data.get("comments"):
                form.add_error(
                    "comments",
                    "Comments are required when any item is marked Unsatisfactory."
                )
            else:
                inspection.save()
                # 🔔 SAFETY EMAIL
                send_safety_inspection_email(inspection, request.user)
                return redirect("safety_home")
        else:
            print("FORM ERRORS:", form.errors)
    else:
        form = JobsiteSafetyInspectionForm()

    return render(
        request,
        "new_jobsite_safety_inspection.html",
        {"form": form}
    )


@login_required
def jobsite_safety_inspection_detail(request, inspection_id):
    inspection = get_object_or_404(JobsiteSafetyInspection, id=inspection_id)

    send_data = {
        "inspection": inspection,
        "unsatisfactory_items": inspection.get_unsatisfactory_items(),
        "safety_score": inspection.safety_score(),
        "inspection_items": inspection.inspection_items(),  # 👈 ADD THIS
    }

    return render(
        request,
        "jobsite_safety_inspection_detail.html",
        send_data
    )




@login_required
def close_job(request, job_number):
    job = get_object_or_404(Jobs, job_number=job_number)

    if request.method != "POST":
        return redirect('job_page', jobnumber=job.job_number)
    #imported code from other section
    if job.is_closed:
        email_message = f"Job {job.job_number} {job.job_name} has been re-opened. {request.POST['notes']}. Please re-open the job in Sirius and MC.  Pull Closed Job Folder {job.closed_job_number}."
        recipients = ["admin1@gerloffpainting.com", "admin2@gerloffpainting.com",
                      "warehouse@gerloffpainting.com", "victor@gerloffpainting.com", "joe@gerloffpainting.com"]

        JobNotes.objects.create(job_number=job,
                                note=f"Job Reopened. {request.POST['notes']}. Closed Job Number #{job.closed_job_number}",
                                type="auto_misc_note",
                                user=Employees.objects.get(user=request.user),
                                date=date.today())
        check_sender = Employees.objects.filter(
            user=request.user).first() if request.user.is_authenticated else None
        sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
        try:
            Email.sendEmail("Re-Open Job - " + job.job_name, email_message,
                            recipients, False, sender)
            messages.success(
                request,
                f"Email Successfully Sent."
            )
        except:
            messages.error(request,
                f"Re Open Job Email Failed. Please email manually to reopen in sirius and mc."
            )
        job.is_closed = False
        job.save()
        return redirect('job_page', jobnumber=job.job_number)
    if Inventory.objects.filter(job_number=job, is_closed=False).exists():
        message = "Job: " + job.job_name + " is closed. The following equipment is assigned to the job and must be returned immediately!\n "

        recipients = ["admin1@gerloffpainting.com", "admin2@gerloffpainting.com",
                      "warehouse@gerloffpainting.com", "victor@gerloffpainting.com","joe@gerloffpainting.com"]
        if job.superintendent.email is None:
            message = message + "\n No email address for " + str(job.superintendent)
        else:
            recipients.append(job.superintendent.email)
        for x in Inventory.objects.filter(job_number=job, is_closed=False):
            if x.number:
                message = message + "\n -" + x.item + " GP Number #" + x.number
            else:
                message = message + "\n -" + x.item + " -No GP Number! "
        check_sender = Employees.objects.filter(
            user=request.user).first() if request.user.is_authenticated else None
        sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
        try:
            Email.sendEmail("Closed Job - " + job.job_name, message,
                            recipients, False, sender)
            messages.success(
                request,
                f"Email Successfully Sent To Warehouse About Equipment"
            )
        except:
            messages.error(request,
                f"Equipment Email Failed. Please tell Warehouse Manager there is equipment assigned to closed job."
            )
    if Subcontracts.objects.filter(is_closed=False, job_number=job).exists():
        message = "Job: " + job.job_name + " cannot be closed. The following subcontracts are still open!\n "

        recipients = ["admin1@gerloffpainting.com", "admin2@gerloffpainting.com",
                      "joe@gerloffpainting.com"]
        for x in Subcontracts.objects.filter(is_closed=False, job_number=job):
            if x.po_number:
                message += "\n -" + x.subcontractor.company + " - PO# " + x.po_number + "! "
            else:
                message += "\n -" + x.subcontractor.company + " - PO# N/A!"
        check_sender = Employees.objects.filter(
            user=request.user).first() if request.user.is_authenticated else None
        sender = check_sender.email if check_sender else "operations@gerloffpainting.com"
        try:
            Email.sendEmail("Closed Job Error- " + job.job_name, message,
                            recipients, False, sender)
            messages.success(request,"Can't Close Job- Open Subcontract! Email Sent..")
            success = True
        except:
            messages.error(request,"Email Failed to send. Please note that the job can't be closed because there are open subcontractors")
        return redirect('job_page', jobnumber=job.job_number)


    #end of imported code
    open_change_orders = ChangeOrders.objects.filter(
        job_number=job,
        is_closed=False,
        is_approved=False
    ).exists()

    if open_change_orders:
        messages.error(request, "This job cannot be closed because there are open change orders.")
        return redirect('job_page', jobnumber=job.job_number)

    raw_cost = request.POST.get("cumulative_costs_at_closing", "").strip()

    try:
        cumulative_costs = Decimal(raw_cost)
    except (InvalidOperation, TypeError):
        messages.error(request, "Please enter a valid total job cost.")
        return redirect('job_page', jobnumber=job.job_number)
    last_number = Jobs.objects.aggregate(
        max_num=Max('closed_job_number')
    )['max_num']

    next_number = (last_number or 0) + 1
    job.is_closed = True
    job.closed_job_number = next_number
    job.ar_closed_date = date.today()
    job.cumulative_costs_at_closing = cumulative_costs
    job.was_previously_closed = True
    job.previously_closed_date = date.today()
    job.save()
    closing_employee = Employees.objects.filter(user=request.user).first()
    complete_all_job_tasks(job, employee=closing_employee)
    JobNotes.objects.create(job_number=job,
                            note=f"Job Closed. Closed Job Number {job.closed_job_number}",
                            type="auto_misc_note",
                            user=closing_employee,
                            date=date.today())
    if job.current_contract_amount() != 0:
        final_contract_amount = int(job.current_contract_amount())
        profit = final_contract_amount - cumulative_costs
        profit_percent = round((profit / final_contract_amount) * 100,2)
    else:
        final_contract_amount = 0
        profit_percent = 0
    subject = f"Job Closed - {job.job_number} {job.job_name}"
    subbed_out_text = ""

    if job.is_painting_subbed:
        subbed_out_text = "Job Was Subbed Out!\n\n"

    body = (
        "Job Closed in Trinity.\n"
        f"{job.job_number} {job.job_name}\n"
        f"{subbed_out_text}"
        f"Superintendent: {job.superintendent.first_name} {job.superintendent.last_name}\n"
        f"Estimator: {job.estimator.first_name} {job.estimator.last_name}\n"
        f"GC: {job.client.company}\n"
        f"\n"
        f"Final Contract Amount: ${final_contract_amount}\n"
        f"Final Job Costs: ${cumulative_costs}\n"
        f"Profit: {profit_percent}%\n"
        f"\n"
        f"Closed Job Number: {next_number}\n"
        f"Please close job in Sirius and MC"
    )
    recipients = ["admin2@gerloffpainting.com", "bridgette@gerloffpainting.com","gene@gerloffpainting.com","victor@gerloffpainting.com","joe@gerloffpainting.com"]

    try:
        check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
        sender = check_sender.email if check_sender and check_sender.email else "bridgette@gerloffpainting.com"
        Email.sendEmail(subject, body, recipients, False,sender)
        messages.success(
            request,
            f"Email Successfully Sent and Job Closed."
        )
    except:
        messages.error(request,
                       f"There was an error sending email. Please manually send email. Final Contract Amount: {final_contract_amount}.Profit: {profit_percent}% ")

    return redirect('job_page', jobnumber=job.job_number)




def jobs_ready_to_close(request):
    #test
    if request.method == "POST":
        if "new_closing_note" in request.POST:
            job_id = request.POST.get("job_id")
            note_text = request.POST.get("new_closing_note", "").strip()

            if job_id and note_text:
                job = Jobs.objects.get(job_number=job_id)
                employee = Employees.objects.filter(user=request.user).first()

                JobNotes.objects.create(
                    job_number=job,
                    note=note_text,
                    type="closing_note",
                    user=employee,
                    date=date.today()
                )

            return redirect("jobs_ready_to_close")

    jobstable = list(
        Jobs.objects
        .filter(is_labor_done=True,is_closed=False)
        .annotate(
            open_cos_work_done=Count(
                'changeorders',
                filter=Q(
                    changeorders__is_closed=False,
                    changeorders__is_approved_to_bill=False,
                    changeorders__is_work_complete=True,
                ),
                distinct=True
            ),
            open_cos_work_not_done=Count(
                'changeorders',
                filter=Q(
                    changeorders__is_closed=False,
                    changeorders__is_approved_to_bill=False,
                    changeorders__is_work_complete=False,
                ),
                distinct=True
            ),
        )
        .order_by('job_number')
    )

    for job in jobstable:
        latest_note = JobNotes.objects.filter(
            job_number=job,
            type="closing_note"
        ).order_by("-date", "-id").first()

        job.latest_closing_note = latest_note.note if latest_note else ""
        job.latest_closing_note_date = latest_note.date if latest_note else None
        job.closing_notes = JobNotes.objects.filter(
            job_number=job,
            type="closing_note"
        ).order_by("-date", "-id")

    return render(request, 'jobs_ready_to_close.html', {
        'jobstable': jobstable,
    })


@csrf_exempt
def complete_work_order(request):

    if request.method != "POST":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this work order failed to post to Trinity - POST required"
        })

    secret = request.headers.get("X-Excel-Secret")

    if secret != "GerloffWorkOrder2026":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this work order failed to post to Trinity - Unauthorized"
        })

    job_number = request.POST.get("job_number")

    if not job_number:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this work order failed to post to Trinity - Missing job number"
        })

    try:

        job = Jobs.objects.get(job_number=job_number)

        job.is_work_order_done = True
        job.save()

        _complete_work_order_pm_task(job)

        return JsonResponse({
            "success": True,
            "message": "This work order was successfully updated in Trinity: " + str(job.job_number)
        })

    except Jobs.DoesNotExist:

        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this work order failed to post to Trinity - Job not found"
        })

@csrf_exempt
def import_super_from_mc(request):

    if request.method != "POST":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - POST required"
        })

    secret = request.headers.get("X-Excel-Secret")

    if secret != "GerloffWorkOrder2026":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Unauthorized"
        })

    job_number = request.POST.get("job_number", "").strip()
    super_name = request.POST.get("super_name", "").strip()

    if not job_number:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Missing job number"
        })

    if not super_name:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Missing superintendent name"
        })

    try:
        job = Jobs.objects.get(job_number=job_number)

        name_parts = super_name.split()

        is_subcontractor = False

        if name_parts and name_parts[-1].lower() == "subcontractor":
            is_subcontractor = True
            name_parts = name_parts[:-1]

        if len(name_parts) < 2:
            return JsonResponse({
                "success": False,
                "error": "Tell Joe that this failed to post to Trinity - Superintendent name must include first and last name"
            })

        first_name = name_parts[0]
        last_name = name_parts[-1]

        employee = Employees.objects.filter(
            first_name__iexact=first_name,
            last_name__iexact=last_name
        ).first()

        if not employee:
            return JsonResponse({
                "success": False,
                "error": "Tell Joe that this failed to post to Trinity - Superintendent not found: " + super_name
            })

        superintendent_changed = job.superintendent_id != employee.pk

        job.superintendent = employee
        job.is_painting_subbed = is_subcontractor
        job.save()

        if superintendent_changed:
            recipients=[]
            check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            sender = check_sender.email if check_sender and check_sender.email else "bridgette@gerloffpainting.com"
            if employee.email:
                recipients.append(employee.email)
                email_message=f"{employee.first_name} {employee.last_name} has been Assigned as Super to {job.job_number} {job.job_name}"
            else:
                recipients.append("bridgette@gerloffpainting.com")
                email_message = f"No email is entered for {employee.first_name} {employee.last_name}. Please let them know they have been Assigned as Super to {job.job_number} {job.job_name}"
            Email.sendEmail("Super Assigned", email_message, recipients, False, sender)

        return JsonResponse({
            "success": True,
            "message": "Job updated in Trinity: "
                       + str(job.job_number)
                       + " - Superintendent: "
                       + employee.first_name
                       + " "
                       + employee.last_name
                       + " - Painting Subbed: "
                       + str(job.is_painting_subbed)
        })

    except Jobs.DoesNotExist:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Job not found"
        })


def _job_not_found_diagnostic_response(job_number, raw_job_number, error_prefix):
    close_matches = list(
        Jobs.objects
        .filter(job_number__icontains=job_number[:5])
        .values_list("job_number", "job_name")[:10]
    )

    return JsonResponse({
        "success": False,
        "error": error_prefix + " - Job not found",
        "raw_received_job_number": raw_job_number,
        "raw_received_job_number_length": len(raw_job_number),
        "raw_received_job_number_character_codes": [ord(character) for character in raw_job_number],
        "received_job_number": job_number,
        "received_job_number_length": len(job_number),
        "received_job_number_character_codes": [ord(character) for character in job_number],
        "trinity_close_matches": [
            {
                "job_number": match[0],
                "job_name": match[1],
            }
            for match in close_matches
        ],
    })


@csrf_exempt
def import_pm_from_mc(request):

    if request.method != "POST":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - POST required"
        })

    secret = request.headers.get("X-Excel-Secret")

    if secret != "GerloffWorkOrder2026":
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Unauthorized"
        })

    raw_job_number = request.POST.get("job_number", "")
    job_number = raw_job_number.strip()
    pm_name = request.POST.get("pm_name", "").strip()

    if not job_number:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Missing job number"
        })

    if not pm_name:
        return JsonResponse({
            "success": False,
            "error": "Tell Joe that this failed to post to Trinity - Missing PM name"
        })

    try:

        job = Jobs.objects.get(job_number=job_number)

        name_parts = pm_name.split()

        if len(name_parts) < 2:
            return JsonResponse({
                "success": False,
                "error": "Tell Joe that this failed to post to Trinity - PM name must include first and last name"
            })

        first_name = name_parts[0]
        last_name = name_parts[-1]

        employee = Employees.objects.filter(
            first_name__iexact=first_name,
            last_name__iexact=last_name
        ).first()

        if not employee:
            return JsonResponse({
                "success": False,
                "error": "Tell Joe that this failed to post to Trinity - PM not found: " + pm_name
            })

        project_manager_changed = job.project_manager_id != employee.pk

        job.project_manager = employee
        job.save()
        if project_manager_changed:
            author = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            reassign_open_work_order_tasks(job, employee, author=author)
        if project_manager_changed:
            recipients=['joe@gerloffpainting.com']
            check_sender = Employees.objects.filter(user=request.user).first() if request.user.is_authenticated else None
            sender = check_sender.email if check_sender and check_sender.email else "bridgette@gerloffpainting.com"
            if employee.email:
                recipients.append(employee.email)
                email_message=f"{employee.first_name} {employee.last_name} has been Assigned as PM to {job.job_number} {job.job_name}"
            else:
                recipients.append("bridgette@gerloffpainting.com")
                email_message = f"No email is entered for {employee.first_name} {employee.last_name}. Please let them know they have been Assigned as PM to {job.job_number} {job.job_name}"
            Email.sendEmail("PM Assigned", email_message, recipients, False, sender)
        return JsonResponse({
            "success": True,
            "message": "Job updated in Trinity: "
                       + str(job.job_number)
                       + " - PM: "
                       + employee.first_name
                       + " "
                       + employee.last_name
        })

    except Jobs.DoesNotExist:
        return _job_not_found_diagnostic_response(
            job_number,
            raw_job_number,
            "Tell Joe that this failed to post to Trinity"
        )


def subtract_months(original_date, months):
    """
    Simple helper so we don't need another package.
    Returns a date roughly X calendar months before original_date.
    """
    month = original_date.month - months
    year = original_date.year

    while month <= 0:
        month += 12
        year -= 1

    # Keep day valid for shorter months.
    day = min(original_date.day, 28)

    return date(year, month, day)


def clockshark_unmapped_jobs(request):
    end_date = timezone.localdate()
    start_date = subtract_months(end_date, 4)

    unmatched_jobs = (
        ClockSharkTimeEntry.objects
        .filter(
            job__isnull=True,
            work_day__gte=start_date,
            work_day__lte=end_date,
        )
        .exclude(job_name__isnull=True)
        .exclude(job_name="")
        .exclude(job_name="Gerloff Painting Inc")
        .exclude(job_name="Sick Leave")
        .exclude(job_name="Requested Day Off")
        .values("job_name")
        .annotate(
            record_count=Count("id"),
            most_recent_record=Max("work_day"),
        )
        .order_by("job_name")
    )

    open_jobs = Jobs.objects.filter(is_closed=False).order_by("job_number")
    all_jobs = Jobs.objects.all().order_by("job_number")

    open_jobs_json = [
        {
            "job_number": job.job_number,
            "job_name": job.job_name or "",
            "label": f"{job.job_number} - {job.job_name}",
        }
        for job in open_jobs
    ]

    all_jobs_json = [
        {
            "job_number": job.job_number,
            "job_name": job.job_name or "",
            "is_closed": job.is_closed,
            "label": f"{job.job_number} - {job.job_name}" + (" (Closed)" if job.is_closed else ""),
        }
        for job in all_jobs
    ]

    send_data = {
        "unmatched_jobs": unmatched_jobs,
        "start_date": start_date,
        "end_date": end_date,
        "open_jobs_json": open_jobs_json,
        "all_jobs_json": all_jobs_json,
    }

    return render(request, "clockshark_unmapped_jobs.html", send_data)


@require_POST
def clockshark_map_job(request):
    clockshark_job_name = request.POST.get("clockshark_job_name", "").strip()
    job_number = request.POST.get("job_number", "").strip()

    if not clockshark_job_name:
        messages.error(request, "Missing ClockShark job name.")
        return redirect("clockshark_unmapped_jobs")

    if not job_number:
        messages.error(request, "Please select a Trinity job.")
        return redirect("clockshark_unmapped_jobs")

    job = get_object_or_404(Jobs, job_number=job_number)

    with transaction.atomic():
        ClockSharkJobMap.objects.update_or_create(
            clockshark_job_name=clockshark_job_name,
            defaults={
                "job": job,
            }
        )

        updated_count = ClockSharkTimeEntry.objects.filter(
            job__isnull=True,
            job_name=clockshark_job_name,
        ).update(
            job=job
        )

        if not job.is_active:
            job.is_active = True
            job.save(update_fields=["is_active"])

    messages.success(
        request,
        f"{updated_count} ClockShark time entries were linked to {job.job_number} - {job.job_name}."
    )

    return redirect("clockshark_unmapped_jobs")


def clockshark_job_weekly_hours(request, job_number):
    job = get_object_or_404(Jobs, job_number=job_number)

    entries = (
        ClockSharkTimeEntry.objects
        .filter(job=job)
        .exclude(work_day__isnull=True)
        .order_by(
            "-work_day",
            "employee_last_name",
            "employee_first_name",
            "clock_in"
        )
    )

    weeks_dict = defaultdict(lambda: {
        "week_start": None,
        "week_end": None,
        "employees": {}
    })

    detail_json = {}

    for entry in entries:
        work_day = entry.work_day

        # Monday = 0, Sunday = 6
        week_start = work_day - timezone.timedelta(days=work_day.weekday())
        week_end = week_start + timezone.timedelta(days=6)

        week_key = week_start.strftime("%Y-%m-%d")

        weeks_dict[week_key]["week_start"] = week_start
        weeks_dict[week_key]["week_end"] = week_end

        first_name = entry.employee_first_name or ""
        last_name = entry.employee_last_name or ""
        employee_name = f"{first_name} {last_name}".strip()

        if not employee_name:
            employee_name = "Unknown Employee"

        employee_key = employee_name.lower().replace(" ", "_")

        effective_hours = entry.hours_adjust if entry.hours_adjust is not None else entry.hours

        if effective_hours is None:
            effective_hours = Decimal("0.00")

        if employee_key not in weeks_dict[week_key]["employees"]:
            detail_key = f"{week_key}_{employee_key}"

            weeks_dict[week_key]["employees"][employee_key] = {
                "employee_name": employee_name,
                "total_hours": Decimal("0.00"),
                "detail_key": detail_key,
            }

            detail_json[detail_key] = {
                "employee_name": employee_name,
                "week_start": week_start.strftime("%m/%d/%Y"),
                "week_end": week_end.strftime("%m/%d/%Y"),
                "entries": []
            }

        weeks_dict[week_key]["employees"][employee_key]["total_hours"] += effective_hours

        clock_in_display = ""
        clock_out_display = ""

        if entry.clock_in:
            clock_in_display = timezone.localtime(entry.clock_in).strftime("%m/%d/%Y %I:%M %p")

        if entry.clock_out:
            clock_out_display = timezone.localtime(entry.clock_out).strftime("%m/%d/%Y %I:%M %p")

        detail_json[weeks_dict[week_key]["employees"][employee_key]["detail_key"]]["entries"].append({
            "work_day_sort": work_day.strftime("%Y-%m-%d"),
            "day_name": work_day.strftime("%a"),
            "clock_in": clock_in_display,
            "clock_out": clock_out_display,
            "hours": str(effective_hours.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "regular_hours": str(entry.hours) if entry.hours is not None else "",
            "hours_adjust": str(entry.hours_adjust) if entry.hours_adjust is not None else "",
        })
    for detail_key, detail_data in detail_json.items():
        detail_data["entries"] = sorted(
            detail_data["entries"],
            key=lambda x: x["work_day_sort"]
        )
    weeks = []

    for week_key, week_data in weeks_dict.items():
        employees = []

        for employee_key, employee_data in week_data["employees"].items():
            employee_data["total_hours"] = employee_data["total_hours"].quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP
            )
            employees.append(employee_data)

        employees = sorted(employees, key=lambda x: x["employee_name"])

        week_total = Decimal("0.00")
        for employee in employees:
            week_total += employee["total_hours"]

        weeks.append({
            "week_start": week_data["week_start"],
            "week_end": week_data["week_end"],
            "employees": employees,
            "week_total": week_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        })

    weeks = sorted(weeks, key=lambda x: x["week_start"], reverse=True)

    send_data = {
        "job": job,
        "weeks": weeks,
        "detail_json": detail_json,
    }

    return render(request, "clockshark_job_weekly_hours.html", send_data)


@csrf_exempt
def upload_new_job_from_excel(request):
    if request.method != "POST":
        return JsonResponse({
            "success": False,
            "error": "POST required"
        }, status=405)

    secret = request.headers.get("X-Excel-Secret")

    if secret != "GerloffWorkOrder2026":
        return JsonResponse({
            "success": False,
            "error": "Unauthorized"
        }, status=401)

    if "upload_file" not in request.FILES:
        return JsonResponse({
            "success": False,
            "error": "Missing upload_file"
        }, status=400)

    fileitem = request.FILES["upload_file"]

    upload_dir = os.path.join(settings.MEDIA_ROOT, "job_upload")
    os.makedirs(upload_dir, exist_ok=True)

    while True:
        upload_token = uuid.uuid4().hex
        upload_path = os.path.join(upload_dir, f"{upload_token}.xlsx")
        try:
            with open(upload_path, "xb") as destination:
                for chunk in fileitem.chunks():
                    destination.write(chunk)
            break
        except FileExistsError:
            continue

    review_url = request.build_absolute_uri(
        reverse("upload_new_job_review", kwargs={"upload_token": upload_token})
    )

    return JsonResponse({
        "success": True,
        "review_url": review_url
    })

@login_required
def upload_new_job_review(request):
    upload_path = os.path.join(
        settings.MEDIA_ROOT,
        "job_upload",
        "Temp.xlsx"
    )

    if not os.path.exists(upload_path):
        return render(request, "upload_new_job.html", {
            "error": "Upload file was not found."
        })

    wb_obj = openpyxl.load_workbook(upload_path)
    sheet_obj = wb_obj["Data"]

    client_name = sheet_obj.cell(row=16, column=2).value
    pm_name = sheet_obj.cell(row=19, column=2).value

    send_data = {}
    send_data["job_name"] = sheet_obj.cell(row=38, column=2).value
    send_data["job_number"] = sheet_obj.cell(row=25, column=2).value
    send_data["new_client"] = client_name
    send_data["new_pm_name"] = sheet_obj.cell(row=19, column=2).value
    send_data["new_pm_phone"] = sheet_obj.cell(row=20, column=2).value
    send_data["new_pm_email"] = sheet_obj.cell(row=21, column=2).value
    send_data["new_super_name"] = sheet_obj.cell(row=22, column=2).value
    send_data["new_super_phone"] = sheet_obj.cell(row=23, column=2).value
    send_data["new_super_email"] = sheet_obj.cell(row=24, column=2).value

    if Clients.objects.filter(company=client_name).exists():
        send_data["client"] = Clients.objects.filter(company=client_name).first()
        send_data["pms_filter"] = ClientEmployees.objects.filter(
            id=send_data["client"],
            is_active=True
        ).order_by("name")

        if ClientEmployees.objects.filter(
            name=pm_name,
            id__company=client_name,
            is_active=True
        ).exists():
            send_data["pm"] = ClientEmployees.objects.filter(
                name=pm_name,
                id__company=client_name
            ).first()

        super_name = sheet_obj.cell(row=22, column=2).value

        if ClientEmployees.objects.filter(
            name=super_name,
            id__company=client_name,
            is_active=True
        ).exists():
            send_data["super"] = ClientEmployees.objects.filter(
                name=super_name,
                id__company=client_name
            ).first()

    if Employees.objects.filter(first_name=sheet_obj.cell(row=39, column=2).value).exists():
        send_data["estimator"] = Employees.objects.filter(
            first_name=sheet_obj.cell(row=39, column=2).value
        ).first()
    else:
        send_data["estimator_name"] = sheet_obj.cell(row=39, column=2).value

    project_manager_name = sheet_obj.cell(row=251, column=2).value

    if project_manager_name:
        split_name = project_manager_name.strip().split(" ", 1)
        first_name = split_name[0]
        last_name = split_name[1] if len(split_name) > 1 else ""

        employee = Employees.objects.filter(
            first_name__iexact=first_name,
            last_name__iexact=last_name
        ).first()

        if employee:
            send_data["project_manager"] = employee
        else:
            send_data["project_manager_name"] = project_manager_name

    send_data["all_clients"] = Clients.objects.all()
    send_data["all_employees"] = Employees.objects.exclude(job_title__description="Painter")
    send_data["data"] = json.dumps(
        list(ClientEmployees.objects.values("name", "id", "person_pk")),
        cls=DjangoJSONEncoder
    )

    return render(request, "job_upload.html", send_data)

@csrf_exempt
def upload_new_job_path_from_excel(request):
    if request.method != "POST":
        return HttpResponse("POST required", status=405)

    secret = request.headers.get("X-Excel-Secret")

    if secret != "GerloffWorkOrder2026":
        return HttpResponse("Unauthorized", status=401)

    server_file_path = request.POST.get("server_file_path", "").strip()

    if not server_file_path:
        return HttpResponse("Missing server_file_path", status=400)

    if not os.path.exists(server_file_path):
        return HttpResponse("File not found: " + server_file_path, status=404)

    allowed_root = r"\\gp2022\company\jobs"

    if not server_file_path.lower().startswith(allowed_root.lower()):
        return HttpResponse("Invalid file path: " + server_file_path, status=403)

    temp_dir = os.path.join(settings.MEDIA_ROOT, "job_upload")
    os.makedirs(temp_dir, exist_ok=True)

    temp_path = os.path.join(temp_dir, "Temp.xlsx")

    shutil.copyfile(server_file_path, temp_path)

    return HttpResponse("OK")

def clean_decimal(value):
    if value is None:
        return None

    value = str(value).strip()

    if value == "":
        return None

    value = value.replace("$", "").replace(",", "")

    if value.startswith("."):
        value = "0" + value

    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def parse_job_summary_txt(lines):
    """
    Parses the fixed-width Job Summary by Job TXT report.

    Expected report columns:
    JOB DESCRIPTION CONTRACT BILLINGS ESTIMATE CUMULATIVE

    Returns list of dictionaries:
    {
        "job_number": "F2940",
        "billings": Decimal("701289.55"),
        "cumulative_costs": Decimal("717586.82")
    }
    """
    parsed_rows = []

    for line in lines:
        line = line.rstrip()

        # Skip headers, page breaks, blanks, and totals
        if not line.strip():
            continue

        if "JOB SUMMARY BY JOB" in line:
            continue

        if line.strip().startswith("JOB"):
            continue

        if "TOTAL ALL JOBS" in line:
            continue

        if line.startswith("\x0c"):
            continue

        # Example line:
        #          F2940 USAA CHESAPE    742032.00    701289.55          .00    717586.82
        match = re.match(
            r"^\s*(?P<job_number>[A-Z0-9]{3,5})\s+"
            r"(?P<description>.*?)\s+"
            r"(?P<contract>-?[\d,]*\.?\d*)\s+"
            r"(?P<billings>-?[\d,]*\.?\d*)\s+"
            r"(?P<estimate>-?[\d,]*\.?\d*)\s+"
            r"(?P<cumulative>-?[\d,]*\.?\d*)\s*$",
            line
        )

        if not match:
            continue

        job_number = match.group("job_number").strip()
        billings = clean_decimal(match.group("billings"))
        cumulative_costs = clean_decimal(match.group("cumulative"))

        if billings is None or cumulative_costs is None:
            continue

        parsed_rows.append({
            "job_number": job_number,
            "billings": billings,
            "cumulative_costs": cumulative_costs,
        })

    return parsed_rows


def parse_job_summary_csv(lines):
    """
    Parses converted CSV with columns:
    job_number,billings,cumulative_costs
    """
    parsed_rows = []
    reader = csv.DictReader(lines)

    for row in reader:
        row = {
            str(k).strip().lower(): v
            for k, v in row.items()
            if k is not None
        }

        job_number = str(row.get("job_number", "")).strip()
        billings = clean_decimal(row.get("billings"))
        cumulative_costs = clean_decimal(row.get("cumulative_costs"))

        if not job_number:
            continue

        if billings is None or cumulative_costs is None:
            continue

        parsed_rows.append({
            "job_number": job_number,
            "billings": billings,
            "cumulative_costs": cumulative_costs,
        })

    return parsed_rows

@login_required
def upload_job_cost_billing_report(request):
    allowed_users = ["joe", "victortampa1"]

    if request.user.username not in allowed_users:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("jobs_home")

    table_rows = []
    missing_jobs = []
    invalid_rows = []
    updated_count = 0
    uploaded = False
    open_jobs_missing_from_report = 0
    if request.method == "POST":
        uploaded = True
        upload_file = request.FILES.get("report_file")

        if not upload_file:
            messages.error(request, "Please select a report file.")

        elif not (
            upload_file.name.lower().endswith(".txt")
            or upload_file.name.lower().endswith(".csv")
        ):
            messages.error(request, "Please upload a .txt or .csv file.")

        else:
            decoded_lines = upload_file.read().decode(
                "utf-8-sig",
                errors="ignore"
            ).splitlines()

            if upload_file.name.lower().endswith(".txt"):
                parsed_report_rows = parse_job_summary_txt(decoded_lines)
            else:
                parsed_report_rows = parse_job_summary_csv(decoded_lines)

            updated_job_numbers = []

            if not parsed_report_rows:
                messages.error(request, "No valid job rows were found in this report.")

            for row in parsed_report_rows:
                job_number = row["job_number"]
                billings = row["billings"]
                cumulative_costs = row["cumulative_costs"]

                if not job_number:
                    invalid_rows.append("Missing job number")
                    continue

                if billings is None:
                    invalid_rows.append(f"Invalid billings for {job_number}")
                    continue

                if cumulative_costs is None:
                    invalid_rows.append(f"Invalid cumulative costs for {job_number}")
                    continue

                try:
                    job = Jobs.objects.get(job_number=job_number)
                except Jobs.DoesNotExist:
                    missing_jobs.append(job_number)
                    continue

                job.billings_to_date = billings
                job.cumulative_costs_at_closing = cumulative_costs
                job.save(update_fields=[
                    "billings_to_date",
                    "cumulative_costs_at_closing",
                ])

                updated_count += 1
                updated_job_numbers.append(job_number)

            # if updated_count:
            #     messages.success(request, f"{updated_count} jobs were updated.")
            #
            # if missing_jobs:
            #     messages.warning(
            #         request,
            #         f"{len(missing_jobs)} job numbers from the report were not found in Trinity."
            #     )

            if invalid_rows:
                messages.warning(
                    request,
                    f"{len(invalid_rows)} rows could not be imported."
                )

            found_job_numbers = set(updated_job_numbers)

            jobs = (
                Jobs.objects
                .filter(is_closed=False)
                .select_related("superintendent")
            )

            for job in jobs:
                was_found_in_report = job.job_number in found_job_numbers

                try:
                    current_contract_amount = job.current_contract_amount()
                except Exception:
                    current_contract_amount = job.contract_amount

                if current_contract_amount is None:
                    current_contract_amount = Decimal("0.00")

                billing_percent = None
                cost_to_billing_percent = None

                has_costs_with_no_billings = False

                if was_found_in_report:
                    billings = job.billings_to_date or Decimal("0.00")
                    cumulative_costs = job.cumulative_costs_at_closing or Decimal("0.00")

                    if current_contract_amount != 0:
                        billing_percent = (billings / current_contract_amount) * Decimal("100")

                    if billings != 0:
                        cost_to_billing_percent = (cumulative_costs / billings) * Decimal("100")
                    elif cumulative_costs > 0:
                        has_costs_with_no_billings = True

                    billings_display = billings
                    cumulative_costs_display = cumulative_costs
                else:
                    billings = None
                    cumulative_costs = None
                    billings_display = "Not Found"
                    cumulative_costs_display = "Not Found"
                    open_jobs_missing_from_report += 1
                table_rows.append({
                    "job_number": job.job_number,
                    "job_name": job.job_name,
                    "superintendent": job.superintendent,
                    "was_found_in_report": was_found_in_report,
                    "billings_to_date": billings,
                    "billings_to_date_display": billings_display,
                    "current_contract_amount": current_contract_amount,
                    "billing_percent": billing_percent,
                    "cumulative_costs_at_closing": cumulative_costs,
                    "cumulative_costs_display": cumulative_costs_display,
                    "cost_to_billing_percent": cost_to_billing_percent,
                    "has_costs_with_no_billings": has_costs_with_no_billings,
                })

            table_rows.sort(
                key=lambda x: (
                    1 if x["was_found_in_report"] else 0,
                    1 if x["has_costs_with_no_billings"] else 0,
                    x["cost_to_billing_percent"] if x["cost_to_billing_percent"] is not None else Decimal("-1")
                ),
                reverse=True
            )

    return render(request, "upload_job_cost_billing_report.html", {
        "table_rows": table_rows,
        "missing_jobs": missing_jobs,
        "invalid_rows": invalid_rows,
        "updated_count": updated_count,
        "uploaded": uploaded,
        "open_jobs_missing_from_report": open_jobs_missing_from_report,
    })
