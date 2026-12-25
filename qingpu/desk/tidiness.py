from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def score_workspaces(original, crops, settings, root, folder):
    """Compare configured operation areas against a tidy reference from the same camera."""
    threshold = settings.get('pixel_delta', 35)
    tolerance = settings.get('free_ratio', 0.05)
    saturation = settings.get('full_deduction_ratio', 0.35)
    if not 0 <= tolerance < saturation <= 1 or not 0 < threshold <= 255:
        raise ValueError('Invalid tidiness scoring thresholds')

    reference = None
    if settings.get('reference_image'):
        try:
            with Image.open(Path(root) / settings['reference_image']) as source:
                if source.size == original.size:
                    reference = source.convert('RGB')
        except OSError:
            pass

    overlay = original.copy()
    regions = []
    for region_id, box, crop in crops:
        region = {
            'roi': region_id, 'bbox_xyxy': box, 'score': None, 'status': 'unknown',
            'grade': 'unknown', 'reasons': [], 'uncertainties': [], 'metrics': {},
        }
        regions.append(region)
        if reference is None:
            region['uncertainties'].append('缺少同机位、同分辨率的整洁参考图')
            continue
        current = np.asarray(crop, dtype=np.int16)
        baseline = np.asarray(reference.crop(box), dtype=np.int16)
        delta = current - baseline
        lighting_shift = np.median(delta, axis=(0, 1))
        if np.max(np.abs(lighting_shift)) > settings.get('max_lighting_shift', 35):
            region['uncertainties'].append('参考图与当前图的整体变化过大')
            continue
        mask = np.max(np.abs(delta - lighting_shift), axis=2) >= threshold
        ratio = float(mask.mean())
        deduction = 100 * float(np.clip((ratio - tolerance) / (saturation - tolerance), 0, 1))
        score = round(100 - deduction)
        grade = 'tidy' if score >= 75 else 'needs_attention' if score >= 60 else 'untidy'
        region.update(score=score, grade=grade, status='tidy' if grade == 'tidy' else 'untidy')
        region['metrics']['workspace_occupancy'] = {
            'ratio': round(ratio, 4), 'deduction': round(deduction, 2),
        }
        region['reasons'].append(f'操作区变化像素占比 {ratio:.1%}')
        alpha = Image.fromarray(mask.astype(np.uint8) * 155)
        overlay.paste(Image.new('RGB', crop.size, '#ffcb45'), tuple(box[:2]), alpha)

    if not regions:
        raise ValueError('At least one workspace ROI is required')
    bounds = (
        min(box[0] for _, box, _ in crops), min(box[1] for _, box, _ in crops),
        max(box[2] for _, box, _ in crops), max(box[3] for _, box, _ in crops),
    )
    original.crop(bounds).save(folder / 'tidiness-original.jpg')
    overlay.crop(bounds).save(folder / 'tidiness-overlay.jpg')
    draw = ImageDraw.Draw(overlay)
    for region in regions:
        draw.rectangle(region['bbox_xyxy'], outline='#ffcb45', width=3)
    overlay.save(folder / 'tidiness.jpg')
    scores = [region['score'] for region in regions]
    score = min(scores) if all(value is not None for value in scores) else None
    grade = next((region['grade'] for region in regions if region['score'] == score), 'unknown')
    return regions, {
        'score': score, 'grade': grade, 'scoring_version': 'workspace-reference-v1',
        'overlay_image': f'{folder.name}/tidiness-overlay.jpg',
        'original_crop_image': f'{folder.name}/tidiness-original.jpg',
    }
