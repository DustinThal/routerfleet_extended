from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from backup.models import BackupProfile
from router_manager.models import Router, SSHKey, SUPPORTED_ROUTER_TYPES, RouterGroup, RouterStatus
from routerlib.encryption import decrypt_value, encrypt_value, mask_passwords_in_csv
from routerlib.functions import test_authentication
from user_manager.models import UserAcl
from .models import CsvData, ImportTask
from .forms import CsvDataForm
import ipaddress
import socket

SUPPORTED_ROUTER_TYPES = [rt[0] for rt in SUPPORTED_ROUTER_TYPES]


def _validate_import_row(task):
    """Return an error message for a processed CSV row, or None.

    The row may come from an older import or from data that was edited by
    hand, so every cell is treated as optional until it has been checked.
    """
    if not isinstance(task, dict):
        return 'The row is not an object.'
    for field in ('name', 'username', 'address', 'router_type'):
        if not str(task.get(field) or '').strip():
            return f'The field "{field}" is empty.'
    try:
        port = int(task.get('port'))
    except (TypeError, ValueError):
        return 'The port is not a number.'
    if not 1 <= port <= 65535:
        return f'The port {port} is outside 1-65535.'
    if str(task.get('router_type')) not in SUPPORTED_ROUTER_TYPES:
        return f'Unknown router type "{task.get("router_type")}".'
    if str(task.get('monitoring', '')).strip().lower() not in ('true', 'false'):
        return 'The monitoring value must be true or false.'
    return None


@login_required()
@require_POST
def run_import_task(request):
    if not UserAcl.objects.filter(user=request.user).filter(user_level__gte=50).exists():
        return render(request, 'access_denied.html', {'page_title': 'Access Denied'})

    # A POST with CSRF, and one transaction: the router and its status are
    # either both created or neither is.
    with transaction.atomic():
        # The row lock makes a second click on "start/resume" wait and then see
        # that this task is no longer pending.
        import_task = get_object_or_404(
            ImportTask.objects.select_for_update(), uuid=request.POST.get('uuid')
        )
        if import_task.import_success or import_task.import_error:
            return JsonResponse({
                'status': 'error',
                'error_message': 'This import task has already been processed.',
            })

        ssh_key = None
        backup_profile = None
        router_group = None

        name = (import_task.name or '').strip()
        if not name:
            error_message = 'The router name is empty.'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        if Router.objects.filter(name=name).exists():
            error_message = f'Router with name "{name}" already exists.'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        if import_task.ssh_key_name:
            ssh_key = SSHKey.objects.filter(name=import_task.ssh_key_name).first()
            if not ssh_key:
                error_message = f'SSH Key with name "{import_task.ssh_key_name}" not found.'
                import_task.import_error = True
                import_task.import_error_message = error_message
                import_task.save()
                return JsonResponse({'status': 'error', 'error_message': error_message})

        address = (import_task.address or '').strip().lower()
        try:
            socket.gethostbyname(address)
        except socket.gaierror:
            try:
                ipaddress.ip_address(address)
            except ValueError:
                error_message = 'The address field must be a valid hostname or IP address.'
                import_task.import_error = True
                import_task.import_error_message = error_message
                import_task.save()
                return JsonResponse({'status': 'error', 'error_message': error_message})

        try:
            port = int(import_task.port)
        except (TypeError, ValueError):
            port = 0
        if not 1 <= port <= 65535:
            error_message = 'Invalid port number'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        if import_task.router_type not in SUPPORTED_ROUTER_TYPES:
            error_message = f'Invalid router_type "{import_task.router_type}"'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        if import_task.backup_profile_name:
            backup_profile = BackupProfile.objects.filter(name=import_task.backup_profile_name).first()
            if not backup_profile:
                error_message = f'Backup Profile with name "{import_task.backup_profile_name}" not found.'
                import_task.import_error = True
                import_task.import_error_message = error_message
                import_task.save()
                return JsonResponse({'status': 'error', 'error_message': error_message})

        if import_task.router_group_name:
            router_group = RouterGroup.objects.filter(name=import_task.router_group_name).first()
            if not router_group:
                error_message = f'Router Group with name "{import_task.router_group_name}" not found.'
                import_task.import_error = True
                import_task.import_error_message = error_message
                import_task.save()
                return JsonResponse({'status': 'error', 'error_message': error_message})

        if not import_task.password and not ssh_key:
            error_message = 'You must provide a password or an SSH Key'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        test_authentication_success, test_authentication_message = test_authentication(
            import_task.router_type, address, port, import_task.username, import_task.password, ssh_key
        )
        if not test_authentication_success:
            if test_authentication_message:
                error_message = 'Could not authenticate: ' + test_authentication_message
            else:
                error_message = 'Could not authenticate to the router. Please check the credentials and try again.'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        try:
            # A savepoint: a unique-name race rolls back this block only, so
            # the task itself can still be marked as failed below.
            with transaction.atomic():
                new_router = Router.objects.create(
                    name=import_task.name, username=import_task.username, password=import_task.password,
                    ssh_key=ssh_key, address=address, port=port, router_type=import_task.router_type,
                    backup_profile=backup_profile, monitoring=import_task.monitoring
                )
        except IntegrityError:
            error_message = f'Router with name "{name}" already exists.'
            import_task.import_error = True
            import_task.import_error_message = error_message
            import_task.save()
            return JsonResponse({'status': 'error', 'error_message': error_message})

        RouterStatus.objects.get_or_create(router=new_router)

        if router_group:
            router_group.routers.add(new_router)
            router_group.save()

        import_task.router = new_router
        import_task.import_success = True
        import_task.ssh_key = ssh_key
        import_task.backup_profile = backup_profile
        import_task.router_group = router_group
        import_task.save()

    return JsonResponse({'status': 'success', 'message': 'Task completed successfully.'})


@login_required()
def view_import_tool_list(request):
    if not UserAcl.objects.filter(user=request.user).filter(user_level__gte=50).exists():
        return render(request, 'access_denied.html', {'page_title': 'Access Denied'})
    import_list = []
    for csv_data in CsvData.objects.all().order_by('-created'):
        import_summary = {
            'csv_data': csv_data,
            'task_count': csv_data.importtask_set.filter(csv_data=csv_data).count(),
            'success_count': csv_data.importtask_set.filter(csv_data=csv_data, import_success=True).count(),
            'error_count': csv_data.importtask_set.filter(csv_data=csv_data, import_error=True).count(),
        }
        if import_summary['task_count'] != import_summary['success_count'] + import_summary['error_count']:
            import_summary['status'] = 'In Progress'
        elif import_summary['error_count'] > 0:
            import_summary['status'] = 'Completed with Errors'
        else:
            if import_summary['task_count'] == 0:
                import_summary['status'] = 'Not started'
            else:
                import_summary['status'] = 'Completed'
        import_list.append(import_summary)
    data = {
        'import_list': import_list,
        'page_title': 'CSV import List',
    }
    return render(request, 'import_tool/import_tool_list.html', context=data)


@login_required()
def view_import_details(request):
    if not UserAcl.objects.filter(user=request.user).filter(user_level__gte=50).exists():
        return render(request, 'access_denied.html', {'page_title': 'Access Denied'})
    csv_data = get_object_or_404(CsvData, uuid=request.GET.get('uuid'))
    import_task_list = ImportTask.objects.filter(csv_data=csv_data).order_by('import_id')
    action = None
    if request.GET.get('view') == 'raw':
        import_view = 'raw'
    elif request.GET.get('view') == 'processed':
        import_view = 'processed'
    else:
        import_view = 'tasks'

    # Every action that changes rows is a POST with CSRF. Only the tab is a GET.
    post_action = request.POST.get('action') if request.method == 'POST' else None

    if post_action == 'create_tasks':
        rows = csv_data.import_data if isinstance(csv_data.import_data, list) else []
        tasks_created = 0
        try:
            with transaction.atomic():
                for index, task in enumerate(rows, start=1):
                    row_error = _validate_import_row(task)
                    if row_error:
                        raise ValueError(f'Row {index}: {row_error}')
                    try:
                        import_id = int(task.get('import_id') or index)
                    except (TypeError, ValueError):
                        raise ValueError(f'Row {index}: the import id is not a number.')
                    import_task, import_task_created = ImportTask.objects.get_or_create(
                        csv_data=csv_data, import_id=import_id, defaults={
                            'name': str(task.get('name') or '').strip(),
                            'username': str(task.get('username') or '').strip(),
                            'password': decrypt_value(str(task.get('password'))) if task.get('password') else '',
                            'address': str(task.get('address') or '').strip(),
                            'port': int(task.get('port')),
                            'router_type': str(task.get('router_type') or '').strip(),
                            'backup_profile_name': str(task.get('backup_profile') or '').strip(),
                            'router_group_name': str(task.get('router_group') or '').strip(),
                            'ssh_key_name': str(task.get('ssh_key') or '').strip(),
                            'monitoring': str(task.get('monitoring') or '').strip().lower() == 'true',
                        }
                    )
                    if import_task_created:
                        tasks_created += 1
        except ValueError as error:
            messages.error(request, f'No tasks created: {error}')
            return redirect(f'/router/import_tool/details/?uuid={csv_data.uuid}')

        if tasks_created > 0:
            messages.success(request, f'Tasks created: {tasks_created}')
        else:
            messages.warning(request, 'No new tasks created.')
        return redirect(f'/router/import_tool/details/?uuid={csv_data.uuid}')

    elif post_action == 'start_import':
        action = 'start_import'
        import_view = 'tasks'

    elif post_action == 'delete_errors':
        tasks_deleted = 0
        with transaction.atomic():
            for task in import_task_list.filter(import_error=True):
                task.delete()
                tasks_deleted += 1
        if tasks_deleted > 0:
            messages.success(request, f'Error tasks deleted: {tasks_deleted}')
        else:
            messages.warning(request, 'No error tasks deleted.')
        return redirect(f'/router/import_tool/details/?uuid={csv_data.uuid}')

    elif post_action == 'delete':
        with transaction.atomic():
            import_task_list.delete()
            csv_data.delete()
        messages.success(request, 'CSV data and all tasks deleted.')
        return redirect('/router/import_tool')

    data = {
        'csv_data': csv_data,
        'action': action,
        'import_task_list': import_task_list,
        'import_view': import_view,
        'page_title': f'Import Details - {csv_data.id}',
    }
    return render(request, 'import_tool/import_details.html', context=data)


@login_required()
def view_import_csv_file(request):
    if not UserAcl.objects.filter(user=request.user).filter(user_level__gte=50).exists():
        return render(request, 'access_denied.html', {'page_title': 'Access Denied'})

    form_description_content = '''
    <strong>CSV Formatting guide</strong>
    <p>For best results, we recommend always using double quotes and coma. ex: "","",""</p>
    <p>
    The header line is required, and the order of the columns must match the following:<br>
    "name","username","password","ssh_key","address","port","router_type","backup_profile","router_group","monitoring"
    </p>

    <strong>Example</strong>
    <pre>
    "name","username","password","ssh_key","address","port","router_type","backup_profile","router_group","monitoring"
    "example host A","admin","","ssh key name","192.168.2.17","22","routeros","default","","true"
    "example host B","admin","mysecret","","192.168.2.18","22","routeros","default","group a","false"
    </pre>

    <strong>After importing</strong>
    <p>After importing, you will be able to review the data and create the import tasks.</p>

    <strong>Delete CSV</strong>
    <p>If you want to delete the CSV data and all tasks, you can do so from the details page. Successfully imported routers will not be removed.</p>
    '''

    form = CsvDataForm(request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            created_groups = []
            for group_name in form.cleaned_data.get('missing_groups', []):
                _, router_group_created = RouterGroup.objects.get_or_create(name=group_name)
                if router_group_created:
                    created_groups.append(group_name)

            csv_data_instance = form.save(commit=False)
            import_data = form.cleaned_data['import_data']
            for row in import_data:
                if row.get('password'):
                    row['password'] = encrypt_value(row['password'])
            csv_data_instance.import_data = import_data
            # Never keep the password column in cleartext in the raw CSV copy
            csv_data_instance.raw_csv_data = mask_passwords_in_csv(form.cleaned_data['raw_csv_data'])
            csv_data_instance.save()

        if created_groups:
            messages.success(request, 'Router Groups created: ' + ', '.join(created_groups))
        messages.success(request, 'CSV data successfully processed and saved.')
        return redirect('/router/import_tool/details/?uuid=' + str(csv_data_instance.uuid))

    data = {
        'form': form,
        'page_title': 'Import CSV File',
        'form_description': {
            'size': '',
            'content': form_description_content
        },

    }

    return render(request, 'generic_form.html', context=data)
