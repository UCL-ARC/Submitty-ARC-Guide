from argparse import ArgumentParser
from pathlib import Path
from datetime import datetime
import json
import os
import grp
import pwd
import re

from sqlalchemy import create_engine, Table, MetaData, bindparam, select, func, insert, update


def change_permissions_recursively(directory, user='submitty_php', group='course_tas_www'):

    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid
    directory = str(directory)

    for root, dirs, files in os.walk(directory):
        for momo in dirs:
            os.chown(os.path.join(root, momo), uid, gid)
        for momo in files:
            os.chown(os.path.join(root, momo), uid, gid)

def move_submission(student, submission_file, root, semester, course, g_id):
    # TODO add team
    history = {'active_version': 0, 'history':[]}

    #FIXME get the timezone from the config file?
    submission_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S+0000 Europe/London')

    fullpath = Path(root) / semester / course / 'submissions' / g_id / student
    if fullpath.exists():
        try:
            with open(fullpath / 'user_assignment_settings.json', 'r') as history_file:
                history = json.load(history_file)
        except FileNotFoundError:
            # Use the blank history
            pass
    else:
        fullpath.mkdir(parents=True, exist_ok=True)

    history['active_version'] += 1
    version = history['active_version']
    submission_info = {'version': version, 'time': submission_time,
                       'who': student, 'type': 'upload'}

    history['history'].append(submission_info)

    with open(fullpath / 'user_assignment_settings.json', 'w') as submithistory:
        json.dump(history, submithistory, indent=4)


    fullpath /= str(version)
    fullpath.mkdir(parents=True, exist_ok=True)
    with open(fullpath / '.submit.timestamp', 'w') as submittime:
        submittime.write(f'{submission_time}\n')
        #FIXME get the timezone from the config file?

    submission_file = Path(submission_file)
    os.rename(submission_file, fullpath / submission_file.name)

    # Set permissions submitty_php / mphy0021_tas_www
    parent_path = Path(root) / semester / course / 'submissions'
    try:
        change_permissions_recursively(parent_path, group=f'{course}_tas_www')
    except:
        print(f'permissions not updated for student {student}\n try: chown -R submitty_php:{course}_tas_www {parent_path}')

    submission_file.parent.rmdir()
    return version, submission_time

def update_submission(student, submission_file, root, semester, course, g_id):

    fullpath = Path(root) / semester / course / 'submissions' / g_id / student
    if fullpath.exists():
        try:
            with open(fullpath / 'user_assignment_settings.json', 'r') as history_file:
                history = json.load(history_file)
        except FileNotFoundError:
            # Use the blank history
            pass
    else:
        raise ValueError("the submission can't be updated")

    version = history['active_version']
    fullpath /= str(version)
    fullpath.mkdir(parents=True, exist_ok=True)

    submission_file = Path(submission_file)
    os.rename(submission_file, fullpath / submission_file.name)

    # Set permissions submitty_php / mphy0021_tas_www
    parent_path = Path(root) / semester / course / 'submissions'
    try:
        change_permissions_recursively(parent_path, group=f'{course}_tas_www')
    except:
        print(f'permissions not updated for student {student}\n try: chown -R submitty_php:{course}_tas_www {parent_path}')

    submission_file.parent.rmdir()
    return version


def update_egd(student_dict, CONFIG_PATH=''):

    with open(os.path.join(CONFIG_PATH, 'database.json')) as open_file:
        OPEN_JSON = json.load(open_file)
        DB_HOST = OPEN_JSON['database_host']
        DB_USER = OPEN_JSON['database_user']
        DB_PASSWORD = OPEN_JSON['database_password']

    with open(os.path.join(CONFIG_PATH, 'submitty.json')) as open_file:
        OPEN_JSON = json.load(open_file)
        DATA_DIR = OPEN_JSON['submitty_data_dir']

    non_hidden_non_ec = 0
    non_hidden_ec = 0
    hidden_non_ec = 0
    hidden_ec = 0

    db_name = "submitty_{}_{}".format(student_dict['semester'], student_dict['course'])

    # If using a UNIX socket, have to specify a slightly different connection string
    if os.path.isdir(DB_HOST):
        conn_string = "postgresql://{}:{}@/{}?host={}".format(DB_USER, DB_PASSWORD, db_name, DB_HOST)
    else:
        conn_string = "postgresql://{}:{}@{}/{}".format(DB_USER, DB_PASSWORD, DB_HOST, db_name)

    engine = create_engine(conn_string)
    db = engine.connect()
    metadata = MetaData()
    data_table = Table('electronic_gradeable_data', metadata, autoload_with=engine)
    query_type = insert(data_table)
    db.execute(query_type,
               {
               'g_id':student_dict['gradeable_id'],
               'user_id':student_dict['user_id'],
               'g_version':student_dict['version'],
               'autograding_non_hidden_non_extra_credit':non_hidden_non_ec,
               'autograding_non_hidden_extra_credit':non_hidden_ec,
               'autograding_hidden_non_extra_credit':hidden_non_ec,
               'autograding_hidden_extra_credit':hidden_ec,
               'submission_time':student_dict['submission_time'][:22]
               })
    db.close()
    engine.dispose()

    # Update eg_version:
    db = engine.connect()
    metadata = MetaData()
    value_table = Table('electronic_gradeable_version', metadata, autoload_with=engine)
    query_type = insert(value_table)
    if student_dict['version'] != 1:
        # Query to know where we need to update
            query_type = (update(value_table)
                .values(
                        active_version=bindparam("u_active_version")
                )
                .where(value_table.c.g_id == bindparam('u_g_id'))
                .where(value_table.c.user_id == bindparam('u_user_id'))
                )
            # we bind "u_g_id" (and others) as we cannot use "g_id" in the where clause for an
            # update. Passing this as an argument to db.execute doesn't cause any issue when we
            # use the insert query (that doesn't have u_g_id)
    db.execute(query_type,
               {
               'g_id':student_dict['gradeable_id'], 'u_g_id':student_dict['gradeable_id'],
               'user_id':student_dict['user_id'], 'u_user_id':student_dict['user_id'],
               'active_version':student_dict['version'], 'u_active_version':student_dict['version']
               })
    db.close()
    engine.dispose()


def add_to_queue(student_dict):
    queue_dict = {'semester': student_dict['semester'],
                  'course': student_dict['course'],
                  'gradeable': student_dict['gradeable_id'],
                  "required_capabilities": "default",
                  "max_possible_grading_time": 1190,
                  "queue_time": student_dict['submission_time'][:24],
                  "user": student_dict['user_id'],
                  "team": "",
                  "who": student_dict['who_id'],
                  "is_team": False,
                  "version": student_dict['version'],
                  'vcs_checkout': False,
                 }

    fullpath = Path('/var/local/submitty/to_be_graded_queue/')
    file_name = "{semester}__{course}__{gradeable}__{user}__{version}".format(**queue_dict)
    with open(fullpath / file_name, 'w') as queue_file:
        json.dump(queue_dict, queue_file, indent=4)
    uid = pwd.getpwnam('submitty_php').pw_gid
    gid = grp.getgrnam('submitty_daemonphp').gr_gid
    os.chown(str(fullpath / file_name), uid, gid)


def runit():
    parser = ArgumentParser(description='Generates submitty file from moodles input.')
    parser.add_argument('course', help='course name')
    parser.add_argument('semester', help='semester of the course')
    parser.add_argument('gradeable_id', help='gradeable id for this assignment')
    parser.add_argument('--directory', '-d', default='.', help='relative or absolute directory with all the submissions')
    parser.add_argument('--fileext', '-e', default='.tar.gz', help='Uses the given file extension to find the files to use')
    parser.add_argument('--update', '-u', action="store_true", help='Does not create a new submission but update previous ones')
    args = parser.parse_args()

    settings = {'root': '/var/local/submitty/courses/',
                'semester': args.semester,
                'course': args.course,
                'g_id': args.gradeable_id, # directory / unique name
                }

    CONFIG_PATH = '/usr/local/submitty/config'

    dirsubs = Path(args.directory)
    assert dirsubs.is_dir()

    def get_file_student(name, ext):
        root = dirsubs / f'Participant_{name}_assignsubmission_file' # NOTE: With an ending '_' if anonymous!
        return [l for l in root.glob(f'*{ext}')][0] # FIXME how can I warn when it's empty without failing?

    student_pattern = re.compile(r'Participant_(.*)_assignsubmission', flags=0)
    student_name = [student_pattern.search(directory.name).group(1) for directory in dirsubs.glob('Participant*')]
    student_list = [(name, get_file_student(name, ext=args.fileext)) for name in student_name]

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
        if args.update:
            version = update_submission(student, submission_file, **settings)
        else:
            version, sub_time = move_submission(student, submission_file, **settings)
            student_detail['version'] = version
            student_detail['submission_time'] = sub_time
    
            # Update database
            update_egd(student_detail, CONFIG_PATH=CONFIG_PATH)
    
            # Add file for queuing
            add_to_queue(student_detail)
    if args.update:
        print("Run the regrade script")


if __name__ == "__main__":
    runit()
