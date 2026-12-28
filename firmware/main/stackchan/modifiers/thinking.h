/*
 * Becky's thinking face: eyes and head look up, question marks appear above her head. Call restore() before removing it.
 */
#pragma once
#include "../modifiable.h"
#include "../avatar/decorators/decorators.h"
#include <smooth_ui_toolkit.hpp>
#include <cstdint>
#include <memory>

namespace stackchan {

class ThinkingModifier : public Modifier {
public:
    void _update(Modifiable& stackchan) override
    {
        if (_active || !stackchan.hasAvatar()) {
            return;
        }
        _active = true;

        auto& avatar    = stackchan.avatar();
        _left_eye_pos   = avatar.leftEye().getPosition();
        _right_eye_pos  = avatar.rightEye().getPosition();
        _mouth_pos      = avatar.mouth().getPosition();
        _mouth_rotation = avatar.mouth().getRotation();
        avatar.leftEye().setPosition({0, -80});
        avatar.rightEye().setPosition({0, -80});
        avatar.mouth().setPosition({0, 0});
        avatar.mouth().setRotation(3540);  // 6 degrees, one corner up
        _question_id = avatar.addDecorator(std::make_unique<avatar::QuestionDecorator>(lv_screen_active()));

        auto& motion = stackchan.motion();
        if (!motion.isModifyLocked()) {
            const auto angles = motion.getCurrentAngles();
            _prev_yaw         = angles.x;
            _prev_pitch       = angles.y;
            _head_moved       = true;
            // Same upper limit as the head-pet reaction (540; the servo itself stops at 870).
            motion.moveWithSpeed(_prev_yaw, uitk::clamp(_prev_pitch + 180, 300, 540), 200);
        }
    }

    void restore(Modifiable& stackchan)
    {
        if (!_active || !stackchan.hasAvatar()) {
            return;
        }
        _active = false;

        auto& avatar = stackchan.avatar();
        avatar.removeDecorator(_question_id);
        avatar.leftEye().setPosition(_left_eye_pos);
        avatar.rightEye().setPosition(_right_eye_pos);
        avatar.mouth().setPosition(_mouth_pos);
        avatar.mouth().setRotation(_mouth_rotation);

        auto& motion = stackchan.motion();
        if (_head_moved && !motion.isModifyLocked()) {
            motion.moveWithSpeed(_prev_yaw, _prev_pitch, 200);
        }
    }

private:
    bool _active     = false;
    bool _head_moved = false;
    int _question_id = -1;
    uitk::Vector2i _left_eye_pos;
    uitk::Vector2i _right_eye_pos;
    uitk::Vector2i _mouth_pos;
    int _mouth_rotation = 0;
    int _prev_yaw       = 0;
    int _prev_pitch     = 0;
};

}  // namespace stackchan
