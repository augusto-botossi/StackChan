/*
 * Question marks above the head while Becky thinks. Same construction as heart.cpp.
 */
#include "decorators.h"
#include <hal/hal.h>

using namespace uitk;
using namespace uitk::lvgl_cpp;
using namespace stackchan::avatar;

LV_IMAGE_DECLARE(decorator_question);

static const lv_color_t _question_color = lv_color_hex(0xFFD23C);
static const int _question_steps        = 4;  // 1, 2, 3 marks, then all three once more

struct QuestionMark_t {
    int x;
    int y;
    int rotation;  // 0.1 degrees
};
static const QuestionMark_t _question_marks[] = {{-44, -80, 3420}, {0, -94, 0}, {44, -80, 180}};

QuestionDecorator::QuestionDecorator(lv_obj_t* parent, uint32_t animationIntervalMs)
    : _animation_interval_ms(animationIntervalMs)
{
    for (size_t i = 0; i < _marks.size(); i++) {
        _marks[i] = std::make_unique<Image>(parent);
        _marks[i]->setSrc(&decorator_question);
        _marks[i]->setAlign(LV_ALIGN_CENTER);
        _marks[i]->setPos(_question_marks[i].x, _question_marks[i].y);
        _marks[i]->setTransformPivot(decorator_question.header.w / 2, decorator_question.header.h / 2);
        _marks[i]->setRotation(_question_marks[i].rotation);
        _marks[i]->setImageRecolorOpa(LV_OPA_COVER);
        _marks[i]->setImageRecolor(_question_color);
        _marks[i]->setHidden(i > 0);
    }
    _next_animation_tick = GetHAL().millis() + _animation_interval_ms;
}

void QuestionDecorator::_update()
{
    const uint32_t now = GetHAL().millis();
    if (now < _next_animation_tick) {
        return;
    }
    _next_animation_tick = now + _animation_interval_ms;
    _step                = (_step + 1) % _question_steps;
    for (size_t i = 0; i < _marks.size(); i++) {
        _marks[i]->setHidden(static_cast<int>(i) > _step);
    }
}
