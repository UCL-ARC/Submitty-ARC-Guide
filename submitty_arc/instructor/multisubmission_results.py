from argparse import ArgumentParser
from pathlib import Path
from datetime import datetime
import json
import os
import grp
import pwd
import re
import shutil

def change_permissions_recursively(directory, user='submitty_php', group='course_tas_www'):

    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid
    directory = str(directory)

    for root, dirs, files in os.walk(directory):
        for momo in dirs:
            os.chown(os.path.join(root, momo), uid, gid)
        for momo in files:
            os.chown(os.path.join(root, momo), uid, gid)

def find_latest_results(results_dir):
    return max(results_dir.glob('*'))
def move_results(student, results_dir, root, semester, course, g_id):

    results_directory = f'{root}/{semester}/{course}/results/{g_id}/{student}'
    test_directory = find_latest_results(Path(results_directory)) / 'details' / results_dir.name
    shutil.copytree(results_dir, test_directory, dirs_exist_ok=True)

    # Set permissions submitty_daemon / compo0233_marking_tas_www
    user = 'submitty_daemon'
    try:
        change_permissions_recursively(test_directory, user=user, group=f'{course}_tas_www')
    except:
        print(f'permissions not updated for student {student}\n try: chown -R {user}:{course}_tas_www {parent_path}')

    shutil.rmtree(results_dir.parent)


def runit():
    parser = ArgumentParser(description='Populate results on a particular course after submitty has run.')
    parser.add_argument('course', help='course name')
    parser.add_argument('semester', help='semester of the course')
    parser.add_argument('gradeable_id', help='gradeable id for this assignment')
    parser.add_argument('test_id', help='test number that needs to be included')
    parser.add_argument('--directory', '-d', default='.', help='relative or absolute directory with all the submissions')

    # NOTE: no updating the database and assuming the last submission the active one. FIXME
    args = parser.parse_args()

    settings = {'root': '/var/local/submitty/courses/',
                'semester': args.semester,
                'course': args.course,
                'g_id': args.gradeable_id, # directory / unique name
                }

    CONFIG_PATH = '/usr/local/submitty/config'

    dirsubs = Path(args.directory)
    assert dirsubs.is_dir()

    def get_results_student(name, test):
        root = dirsubs / f'Participant_{name}_assignsubmission_file' # NOTE: With an ending '_' if anonymous!
        return [l for l in root.glob(f'*{test}')][0] # FIXME how can I warn when it's empty without failing?

    student_pattern = re.compile(r'Participant_(.*)_assignsubmission', flags=0)
    student_name = [student_pattern.search(directory.name).group(1) for directory in dirsubs.glob('Participant*')]
    student_list = [(name, get_results_student(name, test=args.test_id)) for name in student_name]

    for student, submission_file in student_list:
        print(student, submission_file)
        student_detail = {'semester': settings['semester'],
                          'course': settings['course'],
                          'gradeable_id': settings['g_id'],
                          'user_id': student,
                          'team_id': False,
                          'who_id': student,
                          'is_team': False,
                          'version': 0,
                          'submission_time': ''}

        # Move file to submissions
        move_results(student, submission_file, **settings)

if __name__ == "__main__":
    runit()
