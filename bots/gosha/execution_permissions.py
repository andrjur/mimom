"""Set execution permissions explicitly for both fresh and resumed requests."""


def sandbox_for(user_id, owner_id):
    # Only the registered owner requested full local execution access.
    # Missing identities must never select the owner policy.
    if user_id is not None and owner_id is not None and str(user_id) == str(owner_id):
        return 'danger-full-access'
    return 'workspace-write'


def command(executable, root, answer, user_id, owner_id, thread=None, image=None):
    args = [str(executable), 'exec']
    if thread:
        args.append('resume')
    args += ['--json', '--skip-git-repo-check', '-c', 'approval_policy="never"',
             '-c', 'sandbox_mode="' + sandbox_for(user_id, owner_id) + '"']
    if not thread:
        args += ['-C', str(root)]
    args += ['-o', str(answer)]
    if image:
        args += ['-i', str(image)]
    if thread:
        args.append(str(thread))
    args.append('-')
    return args
