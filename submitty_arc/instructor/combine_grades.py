'''
convention:
*marks* are the possible points one can take
*totals* are the results
'''
import csv
import re
import glob
import json
from pathlib import Path
from argparse import ArgumentParser
import shutil
import random
import warnings
import math

import jinja2
import yaml
import pandas as pd

from ..utils.md2tex import mdcomment2tex

ROOT_PKG = Path(__file__).absolute().parent.parent

def set_jinja_latex_env():
    return jinja2.Environment(block_start_string=r'\BLOCK{',
                              block_end_string='}',
                              variable_start_string=r'\VAR{',
                              variable_end_string='}',
                              comment_start_string=r'\#{',
                              comment_end_string='}',
                              line_statement_prefix='%%',
                              line_comment_prefix='%#',
                              trim_blocks=True,
                              autoescape=False,
                              loader=jinja2.FileSystemLoader(ROOT_PKG / 'utils' / 'latex_template'))

def remove_ta_internal_comments(list_comments):
    '''
    Removes TA's internal comments, coded as `%% internal %%`
    '''
    return list(filter(lambda x: x, [re.sub(r'^-\s*', '', re.sub('%%.+?%%', '', comment).strip()) for comment in list_comments]))

def texify_comments(list_comments):
    return mdcomment2tex("\n".join(["- " + com for com in remove_ta_internal_comments(list_comments)]))


class Question:
    def __init__(self, input_dict, remove_title=""):
        self.title = input_dict.get('title', "")
        title_tex = self.title
        if remove_title:
            title_tex = self.title.replace(remove_title, r"REMOVEME").strip()
        self.title_tex = mdcomment2tex(title_tex)
        self.marks = input_dict.get('marks', 0)
        self.manual = input_dict.get('manual', 0)
        self.auto = input_dict.get('auto', 0)
        self.auto_factor = input_dict.get('auto_factor', 1)
        self.manual_factor = input_dict.get('manual_factor', 1)
        self.given = input_dict.get('given', False)
        self._comments = []
        self._points_auto = 0
        self._points_manual = 0
        try:
            self._conversion = self.marks / (self.manual * self.manual_factor + self.auto * self.auto_factor)
        except ZeroDivisionError:
            self._conversion = 0

    def set_points(self, auto, manual):
        self._points_auto = auto
        self._points_manual = manual

    @property
    def total_auto(self):
        return (self._points_auto * self.auto_factor) * self._conversion

    @property
    def total_manual(self):
        points = (self._points_manual * self.manual_factor) * self._conversion
        return points

    @property
    def total(self):
        if self.total_manual <= 0:
            return self.total_manual #  returns penalties that can be < 0
        return max(0, min(self.total_auto + self.total_manual, self.marks))

    def add_comments(self, comments):
        self._comments += comments if type(comments) == list else [comments]

    @property
    def comments(self):
        return texify_comments(self._comments)


class Section:
    def __init__(self, section_dict):
        self.title = mdcomment2tex(section_dict.get("title", "").replace("  ", " "))
        self.description = mdcomment2tex(section_dict.get("description", ""))
        self.marks = section_dict.get("marks", 0)
        self._stitle = section_dict.get("stitle", "").replace("  ", " ")
        remove_title = section_dict.get("remove", '')
        questions = {q: qval for q, qval in section_dict.items() if "Question" in q}  # So the enumerate only counts questions
        self.Questions = {i: Question(q_val, remove_title) for i, q_val in enumerate(questions.values(), start=1)}
        self.__check_marks()

    def __check_marks(self):
        questions_marks = sum([q.marks for q in self.Questions.values()])
        # Allows for larger or equal sum of marks (they will be capped)
        assert self.marks <= questions_marks, f"expected total of {self.marks} but got {questions_marks} for section: {self.title}"
        if self.marks < questions_marks:
            warnings.warn(f"Note that {questions_marks} > {self.marks} - for {self.title} and is going to be capped.")

    @property
    def total(self):
        total_sections = sum([q.total for q in self.Questions.values()])
        if self.marks == 0:
            return total_sections
        return max(0, min(total_sections, self.marks))


class Assignment:
    def __init__(self, assignment_dict):
        self.meta = assignment_dict['meta']
        self.groups = assignment_dict.get('groups')
        self.Sections = {sect: Section(sect_val) for sect, sect_val in assignment_dict['sections'].items()}
        self.meta['will_weight'] = 'practices' in assignment_dict['sections']
        self.__check_marks()

    def __calculate_weight(self):
        if self.meta['will_weight']:
            section_practice = self.Sections["practices"].total
            if 'Penalty' in self.Sections.keys():
                section_practice += self.Sections["Penalty"].total
            if section_practice <= 20:
                weight = 0.4
            elif section_practice >= 82.5:
                weight = 1.1
            else:
                fx = (section_practice/100 - 0.2) / (0.825 - 0.2)
                weight = 0.4 + (1.1 - 0.4)*math.exp( (fx - 1)**2 / ((fx - 1)**2 -1) )
            self.meta['weight'] = weight
            self.meta['practices'] = section_practice
    
    def __check_marks(self):
        if "practices" in self.Sections:
            sections_marks = sum(section.marks for section in self.Sections.values() if section.title != "Practices")
            # TODO: someway to check that the marks of practices adds up. At the moment done through sections.
        else:
            sections_marks = sum([s.marks for s in self.Sections.values()])
        assert self.meta['marks'] == sections_marks, f"Expected total of {self.meta['marks']} but got {sections_marks} for this assignment"

    def __create_penalty_sect(self, penalty):
        assert len(penalty) == 2, f"The penalties has to contain two elements, the penalty and its reason"
        penalty_section = {'title': "Deductions",
                           "description": "Deductions applied to submission",
                           "Question": {"title": "Penalty", "marks": 0, "manual": 1}}
        self.Sections['Penalty'] = Section(penalty_section)
        q = self.Sections['Penalty'].Questions[1]
        q._conversion = 1
        q.set_points(0, float(penalty[0]))
        q.add_comments(penalty[1])

    def load_results(self, auto, manual, penalty=None):
        auto_results = Auto_grad(auto)
        manual_results = Manual_grad(manual, self.meta['submitty_type'], self.meta['submitty_id'])

        if not manual_results.missing_sections:
            assert auto_results.auto_score == manual_results.auto_score, f"The automatic score doesn't match between the auto ({auto_results.auto_score}) and manual ({manual_results.auto_score}) file for student: {manual_results.student}"
        else:
            warnings.warn(f"student {manual_results.student} has sections awaiting for marking -{'-'.join(manual_results.missing_sections)}")
        autoscore_set = False

        self.meta['student'] = manual_results.student
        for sect, section in self.Sections.items():
            if section._stitle:
                finds = lambda x: section._stitle in x
                autok = next(filter(finds, auto_results.components.keys()), None)
                if autok:
                    autoscore_set = True
                    autoscore = auto_results.components[autok] / len(section.Questions)
                    del auto_results.components[autok]
                    autok = None

            for quest, question in section.Questions.items():
                if not (section._stitle and autoscore_set):
                    autoscore = 0
                findq = lambda x: question.title in x
                autok = next(filter(findq, auto_results.components.keys()), None)
                manualk = next(filter(findq, manual_results.components.keys()), None)
                if autok:
                    autoscore = auto_results.components[autok]
                    del auto_results.components[autok]
                if manualk:
                    question.set_points(autoscore, manual_results.components[manualk]['score'])
                    question.add_comments(manual_results.components[manualk]['comments'])
                    del manual_results.components[manualk]
                else:
                    raise ValueError(f"Not component found for {question.title} - for {self.meta['student']}")

        if penalty:
            self.__create_penalty_sect(penalty)

        auto_components = {qtitle:points for qtitle, points in auto_results.components.items() if points != 0}
        auto_used = len(auto_components) == 0
        if not auto_used:
            warnings.warn(f"Not all auto results have been used: {auto_components=}")
        assert len(manual_results.components) == 0, f"Not all manual results have been used: {manual_results.components=} "
        self.overall_comments = manual_results.comments

    @property
    def total(self):

        if self.meta['will_weight']:
            self.__calculate_weight()
            self.meta['no_practice'] = sum(section.total for section in self.Sections.values() if section.title not in ("Practices", "Deductions"))
            sects = self.meta['no_practice'] * self.meta['weight']
        else:
            sects = sum(section.total for section in self.Sections.values())
        return max(0, min(sects, self.meta['marks']))


    def __repr__(self):
        output = []
        output.append(f"Student: {self.meta['student']}")
        output.append(f"Total: {round(self.total, 2)}/{self.meta['marks']}")
        for sect, section in self.Sections.items():
            output.append(f"    Section: {section.title} -----------------  {round(section.total, 2)}/{section.marks}")
            for quest, question in section.Questions.items():
                output.append(f"           Question: {question.title} -----------------  {round(question.total, 2)}/{question.marks}")
                output.append(f"             {question.comments}")
        return "\n".join(output)

    def to_csv(self, header=False, details=False):
        """
        Generates a row with the total results for each question, useful to collect and analyse stats.
        If used with header will return two rows, one for the header and another for the data.
        If asked for details will show the points for auto and manual for each section.
        """
        # TODO
        raise NotImplementedError


    def to_latex(self, output_prefix='./'):
        """
        The template has been created following the guidance from
        http://eosrei.net/articles/2015/11/latex-templates-python-and-jinja2-generate-pdfs
        and https://miller-blog.com/latex-with-jinja2/
        so the template is "readable" from a Latex text editors
        """
        latex_jinja_env = set_jinja_latex_env()
        template = latex_jinja_env.get_template('student_template.tex')
        with open(Path(output_prefix) / f"{self.meta['student']}.tex", 'w') as texfile:
            texfile.write(template.render(meta=self.meta,
                                          total=round(self.total, 2),
                                          feedback=self.overall_comments,
                                          sections=self.Sections,
                                          ))


    def summary(self, output_prefix='./'):
        """
        """
        header = ["id", "total"]
        marks = [self.meta['student'],round(self.total, 2)]

        for section in self.Sections.values():
            header += [f"*{section.title}"]
            marks += [section.total]
            for question in section.Questions.values():
                header += [question.title]
                marks += [question.total]

        return header, marks

class Manual_grad:
    def __init__(self, json_file, assignment_type=None, assignment_id=None):
        with open(json_file) as fjson:
            manual_results = json.load(fjson)
        self.student = manual_results["user_id"]

        if not assignment_type:
            assignment_type = "Homework"
        else:
            assignment_type = assignment_type.capitalize()
        if not assignment_id:
            assignment = 0
        else:
            ids = [x["id"] for x in manual_results[assignment_type]]
            assignment = ids.index(assignment_id)
        assignment = manual_results[assignment_type][assignment]

        overall_comments = assignment.get("overall_comments", [])
        if not overall_comments:
            overall_comments = {"no_comments": ""}
        self.comments = texify_comments(overall_comments.values())
        self.auto_score = assignment.get("autograding_score", 0)
        self.manual_score = assignment.get("tagrading_score", 0)

        self.components = {x["title"]: {'score': x["score"],
                                        'default': x.get('default_score', 0),
                                        'comments': [y["note"] for y in x["marks"]],
                                        'add_points': sum([y["points"] for y in x["marks"]]),
                                        'lower_clamp': x.get('lower_clamp', 0),
                                        'upper_clamp': x.get('upper_clamp', 100),
                                        } for x in assignment["components"]
                           }
        self.missing_sections = [x['title'] for x in assignment["components"] if len(x['marks']) == 0]
        if self.missing_sections:
            print(self.missing_sections)
        self.__check_manual_addup()
        if not self.missing_sections:
            self.__check_manual_score(json_file)

    def __check_manual_addup(self):
        bad_values = {}
        for comp, values in self.components.items():
            if comp in self.missing_sections:
                continue
            received = values['score']
            total = values['default'] + values['add_points']
            if received != min(max(values['lower_clamp'], total), values['upper_clamp']):
                bad_values[comp] = f"{values['score']} != min( max({values['lower_clamp']}, {values['default']} + {values['add_points']}), {values['upper_clamp']} )"
        if bad_values:
            raise ValueError(f"The following questions for {self.student} have the following incorrect additions:\n{json.dumps(bad_values, indent=4)}")

    def __check_manual_score(self, json_file):
        score = sum([x["score"] for k, x in self.components.items()])
        assert self.manual_score == score, f"The total number of points per component ({score}) doesn't add up to the total ({self.manual_score}); ({json_file})"


class Auto_grad:
    def __init__(self, json_file):
        with open(json_file) as fjson:
            auto_results = json.load(fjson)
        self.auto_score = auto_results.get("automatic_grading_total", 0)
        if not auto_results.get("testcases"):
            # Case for when submitty it hasn't been used and we don't have automated test files
            self.components = {'empty': 0}
        else:
            self.components = {x["test_name"].replace("  ", " "): x['points_awarded'] for x in auto_results["testcases"]}
        self.__check_auto_score()

    def __check_auto_score(self):
        score = sum(x for x in self.components.values())
        assert self.auto_score == score, f"The total number of points per component ({score}) doesn't add up to the total ({self.auto_score})"


def generate_tex_styles(config, outdir='./'):
    latex_jinja_env = set_jinja_latex_env()

    config['meta']['description_tex'] = mdcomment2tex(config['meta']['description'])

    if not Path(outdir).exists():
        Path(outdir).mkdir(parents=True)

    for template in ['ucl_mark.sty', 'assignment_details.tex']:
        style = latex_jinja_env.get_template(template)
        with open(Path(outdir) / template, 'w') as texfile:
            texfile.write(style.render(meta=config['meta']))

    extensions = ['.pdf', '.lco']
    for extra_file in glob.glob(latex_jinja_env.loader.searchpath[0] + '/*'):
        if not Path(extra_file).suffix in extensions:
            continue
        extra_file = Path(extra_file)
        shutil.copyfile(extra_file, Path(outdir) / extra_file.name)



def generate_marks_students(results_path, yamlconfig, outdir='./', penalties=None, second_mark=False):
    """
    Assuming we have a directory with: path/student_id/{automated,manual}.json
    Iterate over them all and produce latex files and a single CSV
    """

    results_path = Path(results_path)
    with open(yamlconfig, 'r') as yamlf:
        config = yaml.load(yamlf, Loader=yaml.FullLoader)

    csvout = Path(outdir) / 'results.csv' #FIXME add course name + date
    generate_tex_styles(config, outdir)

    penalties_dict = {}
    if penalties:
        penalties_df = pd.read_csv(penalties)
        penalties_group = penalties_df.groupby('submission_id').agg({'points': 'sum', 'reason': ''.join})
        penalties_dict = {}
        for row_ind, row in penalties_group.iterrows():
            penalties_dict[str(row.name)] = (row['points'], row['reason'])

    grades = {}
    all_marks = []
    for i,student_id in enumerate(sorted(results_path.iterdir())):
        student = student_id.name
        print(student)
        # skip if one of the directories is the output directory, or the directory doesn't contain automated marks
        if results_path / student_id == Path(outdir) or not (student_id / f'{student}_automated.json').is_file():
            continue
        if student_id.is_dir():
            penalty = penalties_dict.get(student, None)
            std_assignment = Assignment(config)
            std_assignment.load_results(student_id / f'{student}_automated.json',
                                        student_id / f'{student}_manual.json',
                                        penalty=penalty)
            # breakpoint()
            std_assignment.total # just calling it because the first doesn't seem to get the weight key, but the following do.
            if 'weight' in std_assignment.meta:
                grades[student] = {
                    'grade': round(std_assignment.total, 2),
                    'implementation': std_assignment.meta['no_practice'],
                    'practice': std_assignment.meta['practices'],
                    'weight': round(std_assignment.meta['weight'], 2),
                }
            else:
                grades[student] = round(std_assignment.total, 2)
            std_assignment.to_latex(output_prefix=csvout.parent)
            header, marks = std_assignment.summary()
            all_marks.append(marks)
    # write output in csv
    if all_marks:
        summary_file = '20250203_summary.csv'
        with open(summary_file, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerows([header] + all_marks)

        summary_df = pd.DataFrame(all_marks, columns=header)
        from matplotlib import pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
        import numpy as np
        with PdfPages(f"{summary_file.replace('csv', 'pdf')}") as pdf:
            for i in range(1,len(summary_df.columns)-1, 10):
                fig = plt.figure()
                hists = summary_df.iloc[:,i:i+10].hist(figsize=(50,50))
                fig.tight_layout()
                pdf.savefig(dpi=400)
                plt.close()
    # sort by grades
    if second_mark:
        assignment_max = config['meta']['marks']
        grades_sorted = dict(sorted(grades.items(), key=lambda x: x[1]['grade']))
        min2nd_mark = max(5, round(len(grades_sorted) * 0.1))
        fix2nd_mark = len(list(filter(lambda x: needs_second_mark(x[1]['grade'], total=assignment_max), grades_sorted.items())))
        extra_2nd_mark = max(min2nd_mark - fix2nd_mark, 0)
        print(f"{min2nd_mark=}, {fix2nd_mark=}, {extra_2nd_mark=}")

        sample = [""]
        extra_2nd_mark = False
        if extra_2nd_mark:
            sample = random.sample([x[''] for x in filter(lambda x: not needs_second_mark(x[1], total=assignment_max),
                                                         grades_sorted.items())],
                                   extra_2nd_mark)

        with open(csvout, 'w', newline='') as f:
            writer = csv.writer(f)
            columns = ["student_id", "grade", "implementation", "practice", "weight", "2Nd grade", "2nd grade - maybe"]
            if assignment_max != 100:
                columns.insert(2, "total grade")
            writer.writerow(columns)

            def add_extra_columns(items):
                if assignment_max != 100:
                    items[1]['total grade'] = round(items[1][grade] * 100 / assignment_max, 2)
                items[1]['2Nd grade'] = ("Yes" if needs_second_mark(items[1]['grade'], total=assignment_max) else "")
                items[1]['2nd grade - maybe'] = ("Maybe" if items[1]['grade'] in sample else "")
                return tuple([items[0]] + [items[1].get(x, "") for x in columns[1:]])

            writer.writerows(map(add_extra_columns,
                                 grades_sorted.items()))


def needs_second_mark(mark, total=100):
    """
    Provides whether a particular submission is in the provided range that needs second marking
    """
    edge = total / 2.
    limits = [ (l * total) // 100 for l in [59, 69, 55, 65, 85]]
    return mark < edge or int(mark) in limits



# TODO
# Include overall penalties
#

def run_it():
    parser = ArgumentParser(description="Combines the grades of all the students with the right weighting.")
    parser.add_argument('--resultsdir', '-r', default='mphy0021', help='Directory with all the students results')
    parser.add_argument('--config', '-c', default='gamelife', help='assignment you want to collect')
    parser.add_argument('--outdir', '-o', default='.', help='where the output directory will be created')
    parser.add_argument('--penalties', '-p', default=None, help="csv file with id, penalty to apply and comment")
    parser.add_argument('--second_mark', '-s', action="store_true", help="Set to create a results.csv table with who needs to be second marked")
    args = parser.parse_args()

    print(args.penalties)
    generate_marks_students(args.resultsdir, args.config, outdir=Path(args.outdir),
                            penalties=args.penalties, second_mark=args.second_mark)

if __name__ == "__main__":
    run_it()
