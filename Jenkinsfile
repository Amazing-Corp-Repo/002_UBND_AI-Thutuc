pipeline {
    agent any

    triggers {
        // Tự động kiểm tra GitHub định kỳ mỗi 2 phút, nếu có commit mới sẽ tự động Build
        pollSCM('H/2 * * * *')
    }

    environment {
        SOS_API_KEY = 'og9esjEppXkFYptdXFZi9gd5fvYPNZeb1OZwzuP3Q9U'
        SOS_SYNC_KEY = 'L7Ia6CWxrs7vKt9C94WleklYbOQL8ZwR9fKUjUzoXv4'
        SOS_AI_MODE = 'rules'
        APP_HOST = '0.0.0.0'
        APP_PORT = '8300'
    }

    stages {
        stage('Checkout') {
            steps {
                echo '===> [1/5] Kéo mã nguồn mới nhất từ Git...'
                checkout scm
            }
        }

        stage('Prepare Environment') {
            steps {
                echo '===> [2/5] Chuẩn bị file cấu hình môi trường (.env)...'
                sh '''
                    cat << 'EOF' > .env
SOS_API_KEY=og9esjEppXkFYptdXFZi9gd5fvYPNZeb1OZwzuP3Q9U
SOS_SYNC_KEY=L7Ia6CWxrs7vKt9C94WleklYbOQL8ZwR9fKUjUzoXv4
SOS_AI_MODE=rules
APP_HOST=0.0.0.0
APP_PORT=8300
EOF
                '''
            }
        }

        stage('Verify & Build Image') {
            steps {
                echo '===> [3/5] Kiểm tra cú pháp và build thử Docker Image...'
                // Nếu code lỗi cú pháp, thiếu thư viện hay lỗi build -> Pipeline dừng tại đây, không deploy
                sh 'docker compose build'
            }
        }

        stage('Deploy Containers') {
            steps {
                echo '===> [4/5] Triển khai dịch vụ Docker Compose...'
                sh '''
                    # Khởi động dịch vụ
                    docker compose up -d

                    # Chờ 3 giây để Ollama container khởi động sẵn sàng
                    sleep 3

                    # Đảm bảo model Qwen đã được tải vào container Ollama
                    docker exec sos-ai-ollama ollama pull qwen2.5:3b || true
                '''
            }
        }

        stage('Health Check') {
            steps {
                echo '===> [5/5] Kiểm tra sức khỏe dịch vụ AI (Healthcheck)...'
                sh '''
                    sleep 5
                    # Xem trạng thái container
                    docker compose ps

                    # Kiểm tra trực tiếp cổng 8300 bên trong container AI
                    docker exec sos-ai-api python -c "import urllib.request; res = urllib.request.urlopen('http://127.0.0.1:8300/health/live'); assert res.getcode() == 200; print('===> Health status:', res.read().decode())"
                    echo "Service AI hoạt động khỏe mạnh tại cổng 8300!"
                '''
            }
        }
    }

    post {
        success {
            echo '======================================'
            echo '  TRIỂN KHAI SOS-AI THÀNH CÔNG 100%!  '
            echo '======================================'
        }
        failure {
            echo '======================================'
            echo '  DEPLOY THẤT BẠI! Vui lòng xem log.  '
            echo '======================================'
        }
    }
}
