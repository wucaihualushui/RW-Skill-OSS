"""Evidence-bounded graphic phases and stable/readable exposure intervals."""


def check_phases(times, basis, pixel_observed, readability_basis, stable_evidence_valid, minimum, policy_valid):
    findings = []

    def add(code, status, message):
        findings.append({'code': code, 'status': status, 'message': message,
                         'recommendation': '核对对应版本的实际连续画面、阶段时点和本次展示要求，保留人工确认项'})

    report = {'times': times, 'declared_stable_duration_seconds': None,
              'stable_duration_range_seconds': None, 'stable_readable_duration_range_seconds': None,
              'minimum_stable_seconds': minimum, 'minimum_satisfied': None,
              'measurement_quality': 'unverified'}
    required = ['entry_start', 'readable', 'stable_start', 'stable_end', 'exit_start', 'exit_complete']
    missing = [name for name in required if times[name] is None]
    if missing:
        add('PHASE_TIME_MISSING', 'insufficient_evidence', '缺少图解阶段时点：' + '、'.join(missing))
    available = [value for value in times.values() if value is not None]
    same_basis = all(value['basis'] == basis for value in available)
    if not same_basis:
        add('PHASE_BASIS_CONFLICT', 'insufficient_evidence', '图解阶段来自不同时间坐标，需先建立对应关系')
    if not pixel_observed or any(value['quality'] != 'verified' for value in available):
        add('PHASE_TIME_UNVERIFIED', 'insufficient_evidence', '部分图解阶段仅有估计或配置时间，需核对实际画面')

    order_valid = same_basis
    pairs = [('entry_start', 'readable'), ('entry_start', 'stable_start'),
             ('readable', 'exit_complete'), ('stable_start', 'stable_end'),
             ('stable_end', 'exit_complete'), ('stable_end', 'exit_start'), ('exit_start', 'exit_complete')]
    for first_name, last_name in pairs:
        first, last = times[first_name], times[last_name]
        if same_basis and first and last and first['lower'] > last['upper'] + 1e-9:
            order_valid = False
            add('PHASE_ORDER_CONFLICT', 'insufficient_evidence', first_name + '晚于' + last_name + '，阶段记录相互矛盾')

    start, end, readable = times['stable_start'], times['stable_end'], times['readable']
    if order_valid and start and end:
        if (start['quality'] != 'unstable' and end['quality'] != 'unstable'
                and start['lower'] == start['upper'] and end['lower'] == end['upper']):
            report['declared_stable_duration_seconds'] = round(end['lower'] - start['lower'], 9)
        bounded = (pixel_observed and stable_evidence_valid
                   and readability_basis in {'frame_review', 'recorded_frame_measurement'}
                   and start['quality'] == end['quality'] == 'verified')
        if bounded:
            report['stable_duration_range_seconds'] = [max(0, round(end['lower'] - start['upper'], 9)),
                                                       max(0, round(end['upper'] - start['lower'], 9))]
            report['measurement_quality'] = 'bounded_evidence'
            if readable and readable['quality'] == 'verified':
                report['stable_readable_duration_range_seconds'] = [
                    max(0, round(end['lower'] - max(start['upper'], readable['upper']), 9)),
                    max(0, round(end['upper'] - max(start['lower'], readable['lower']), 9)),
                ]
        else:
            add('STABLE_MEASUREMENT_UNVERIFIED', 'insufficient_evidence', '稳定区间缺少可靠实际画面观察或测量记录')

    if minimum is None:
        add('STABLE_REQUIREMENT_UNSPECIFIED', 'insufficient_evidence', '已列图解阶段，展示是否足够尚需本次阅读要求或人工判断')
    elif not policy_valid:
        add('STABLE_POLICY_UNVERIFIED', 'insufficient_evidence', '最短稳定展示要求缺少有效的任务或校准依据')
    else:
        duration = report['stable_readable_duration_range_seconds']
        if duration is None:
            add('STABLE_DURATION_UNVERIFIED', 'insufficient_evidence', '当前证据不能给出稳定且可读时长的可靠范围')
        elif duration[1] < minimum - 1e-9:
            report['minimum_satisfied'] = False
            add('STABLE_EXPOSURE_SHORT', 'confirmed_error', '稳定且可读时长小于本次明确要求')
        elif duration[0] < minimum - 1e-9:
            add('STABLE_EXPOSURE_SHORT', 'suspected_issue', '稳定且可读时长的不确定范围跨越本次要求，需人工确认')
        else:
            report['minimum_satisfied'] = True
    report['status'] = 'human_review_required' if findings else 'checked_with_supplied_policy'
    return report, findings
