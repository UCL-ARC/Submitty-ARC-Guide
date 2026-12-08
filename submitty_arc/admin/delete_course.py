import logging
import shlex
import shutil
import subprocess
import sys
from argparse import ArgumentParser
from pathlib import Path

import create_course

sys.path.append('/usr/local/submitty/sbin/') # To be able to use what submitty has already
import adduser



def delete_course_directory(course, term):
    """ Private repository and main course directories deleted
    """
    private_course_repos = Path('/var/local/submitty/private_course_repositories')
    priv_course_dir = private_course_repos / course / f"{term}"

    course_dir = Path(f"/var/local/submitty/courses/{term}/{course}")

    for cdir in [priv_course_dir, course_dir]:
        try:
            shutil.rmtree(cdir)
            logging.info(f"✅🗄📁 Course directory {cdir} deleted.")
        except Exception as e: #FIXME which option?
            logging.warning(f"❌🗄📁 Deleting course directory {cdir} has failed: {e}.")


def remove_db_associations(course, term):
    # 4. Remove the course and the association from all users to the course from the master database:
    #
    # sudo su postgres
    # psql -d submitty -c "DELETE FROM courses_users WHERE term='<TERM>' AND course='<COURSE>'; DELETE FROM courses WHERE term='<TERM>' AND course='<COURSE>';"
    sql_command = f"DELETE FROM courses_registration_sections where term='{term}' and course='{course}'; DELETE FROM courses_users WHERE term='{term}' AND course='{course}'; DELETE FROM courses WHERE term='{term}' AND course='{course}';"
    psql_cmd = f"psql -d submitty -c \\\"{sql_command}\\\""
    cmd = f"su postgres -c \"{psql_cmd}\""
    run = subprocess.run(shlex.split(cmd), capture_output=True)
    if run.returncode == 0: # Command run OK!
        logging.info(f"🗓☑ {term}:{course} associations removed.")
    else:
        logging.warning(f"🗓❓ {term}:{course} failed to remove associations: {run.stderr.decode()}.")

def remove_db_course(course, term):
    # It may be necessary to first cleanup connections:
    #
    # sudo su postgres
    # psql -d postgres -c "SELECT *, pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = 'submitty_<TERM>_<COURSE>';"
    sql_command = f"SELECT *, pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = 'submitty_{term}_{course}';"
    psql_cmd = f"psql -d postgres -c \\\"{sql_command}\\\""
    cmd = f"su postgres -c \"{psql_cmd}\""
    run = subprocess.run(shlex.split(cmd), capture_output=True)
    if run.returncode == 0: # Command run OK!
        logging.info(f"🗓☑ {term}:{course} Connections cleaned.")
    else:
        logging.warning(f"🗓❓ {term}:{course} failed to clean the connections: {run.stderr.decode()}.")

    # psql -d postgres -c "DROP DATABASE submitty_<TERM>_<COURSE>;"
    sql_command = f"DROP DATABASE submitty_{term}_{course};"
    psql_cmd = f"psql -d postgres -c \\\"{sql_command}\\\""
    cmd = f"su postgres -c \"{psql_cmd}\""
    run = subprocess.run(shlex.split(cmd), capture_output=True)
    if run.returncode == 0: # Command run OK!
        logging.info(f"🗓🗄☑ {term}:{course} db deleted.")
    else:
        logging.warning(f"🗓🗄❓ {term}:{course} failed to delete the db: {run.stderr.decode()}.")

def delete_unix_groups(course, term):
    # FIXME add term?
    for gr in map(lambda x: course + x, ['', '_tas_www', '_archive']):
        cmd = f"groupdel {gr}"
        run = subprocess.run(shlex.split(cmd), capture_output=True)
        if run.returncode == 0: # Command run OK!
            logging.info(f"👥🗄 {gr} group deleted.")
        else:
            logging.warning(f"👥🗄❓ {gr} failed to be deleted: {run.stderr.decode()}.")

def delete_unix_user(user):
    # FIXME check if it's home is empty
    if user == 'ucasper':
        logging.warning(f"👤🗄❌ {user} can't be deleted.")
        return
    cmd = f"userdel -r {user}"
    run = subprocess.run(shlex.split(cmd), capture_output=True)
    if run.returncode == 0: # Command run OK!
        logging.info(f"👤🗄 {user} group deleted.")
    else:
        logging.warning(f"👤🗄❓ {user} failed to be deleted: {run.stderr.decode()}.")



def main():
    parser = ArgumentParser(description="Deletes a course and users on Submitty that are not in other courses")
    parser.add_argument('inputfile', help="Input yaml file with the information needeed.")
    # TODO Add a remove flag to cleanout users, files, etc.
    arguments = parser.parse_args()

    course_properties = create_course.read_config_yaml(arguments.inputfile)

    logging.basicConfig(filename=f'{course_properties["term"]}_{course_properties["course"]}_delete_course.log', level=logging.DEBUG)

    # 1. delete course directory
    #  rm /var/local/submitty/courses/<TERM>/<COURSE>
    delete_course_directory(course_properties['course'], course_properties['term'])

    # 2. If desired, dump contents of course database as a backup:
    #  FIXME: FILL IN THESE INSTRUCTIONS


    # 4. Remove the course and the association from all users to the course from the master database:
    #
    # sudo su postgres
    # psql -d submitty -c "DELETE FROM courses_users WHERE term='<TERM>' AND course='<COURSE>'; DELETE FROM courses WHERE term='<TERM>' AND course='<COURSE>';"

    remove_db_associations(course_properties['course'], course_properties['term'])

    # 3. Remove course database:
    #
    # sudo su postgres
    # psql -d postgres -c "DROP DATABASE submitty_<TERM>_<COURSE>;"
    #
    # It may be necessary to first cleanup connections:
    #
    # sudo su postgres
    # psql -d postgres -c "SELECT *, pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = 'submitty_<TERM>_<COURSE>';"

    remove_db_course(course_properties['course'], course_properties['term'])


    # 5. Remove unix groups and users
    delete_unix_groups(course_properties['course'], course_properties['term'])
    all_users = dict(course_properties['instructor'], **course_properties['ta'])
    for user in all_users:
        delete_unix_user(user)


    # FIXME delete too:
    # - var/local/submitty/daemon_job_queue/{term}__{course}__{assignment}.json

if __name__ == '__main__':
    create_course.check_running_sudo()
    main()
