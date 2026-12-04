"""Trust, refresh or forget the SSH host key pinned for a router.

A router is refused when it presents a key other than the stored one. That is the
point of pinning, but it also means a device that was reinstalled or whose key was
regenerated needs to be trusted again on purpose - and that is what this command
is for. It is never done automatically, because an automatically refreshed pin
would accept whatever answered at the address.
"""
from django.core.management.base import BaseCommand, CommandError

from router_manager.models import Router
from routerlib.functions import connect_to_ssh


class Command(BaseCommand):
    help = 'Trust or refresh the pinned SSH host key of one or more routers.'

    def add_arguments(self, parser):
        parser.add_argument('routers', nargs='*', metavar='ROUTER',
                            help='Router name(s).')
        parser.add_argument('--all', action='store_true',
                            help='Every router that is reachable over SSH.')
        parser.add_argument('--clear', action='store_true',
                            help='Forget the stored key instead of reading it again. '
                                 'The next connection trusts the device again.')

    def handle(self, *args, **options):
        names = options['routers']
        if not names and not options['all']:
            raise CommandError('Name at least one router, or use --all.')

        routers = Router.objects.exclude(router_type='monitoring')
        if names:
            routers = routers.filter(name__in=names)
            missing = set(names) - set(routers.values_list('name', flat=True))
            for name in sorted(missing):
                self.stderr.write(f'{name}: no such router')

        if not routers.exists():
            raise CommandError('No matching router.')

        for router in routers.order_by('name'):
            if options['clear']:
                router.ssh_host_key = None
                router.save(update_fields=['ssh_host_key'])
                self.stdout.write(f'{router.name}: trusted key forgotten')
                continue

            try:
                ssh_client, host_key = connect_to_ssh(
                    router.address, router.port, router.username, router.password,
                    router.ssh_key, expected_host_key=None, return_host_key=True)
                ssh_client.close()
            except Exception as e:
                self.stderr.write(f'{router.name}: could not connect: {e}')
                continue

            if not host_key:
                self.stderr.write(f'{router.name}: the device did not present a host key')
                continue

            previous = router.ssh_host_key
            router.ssh_host_key = host_key
            router.save(update_fields=['ssh_host_key'])
            if previous == host_key:
                self.stdout.write(f'{router.name}: key unchanged ({host_key})')
            elif previous:
                self.stdout.write(f'{router.name}: key changed\n  old: {previous}\n  new: {host_key}')
            else:
                self.stdout.write(f'{router.name}: key trusted ({host_key})')
