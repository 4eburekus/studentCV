
import cv2

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("Камера не найдена")
    exit()

print("Камера работает. Нажми Q для выхода.")

while True:
    ret, frame = camera.read()

    if not ret:
        print("Ошибка получения кадра")
        break

    cv2.imshow("Face Recognition Lab", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

camera.release()
cv2.destroyAllWindows()
